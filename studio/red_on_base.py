from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import tokenize
import xml.etree.ElementTree as ElementTree
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import gate_routes
import spec_rules
from config_loading import tomllib
from stats import build_plan_section, parse_frontmatter

DEFAULT_TIMEOUT_SECONDS = 600
LONGEST_TIMEOUT_SECONDS = 86400
STUDIO_SOURCE = Path(__file__).resolve().parent
PRESETS_PATH = STUDIO_SOURCE / "replay_presets.toml"
PRESETS_INHERITED_BY_NAME = ("pytest", "node")
RUNNER_FIELDS = ("files", "argv", "args", "cwd", "preset", "report", "setup", "link", "timeout_seconds")
REPLAY_PLACEHOLDERS = re.compile(r"\{file\}|\{report\}|\{studio\}")
PYTEST_DIALECT = "pytest-junit"
NODE_DIALECT = "node-junit"
PHASES_DIALECT = "studio-phases"
STRICT_DIALECT = "junit"
DIALECTS = (PYTEST_DIALECT, NODE_DIALECT, PHASES_DIALECT, STRICT_DIALECT)
SPEC_DIRECTORIES = ("specs", ".studio/specs")
NO_NEW_BEHAVIOR_LINE = re.compile(r"^\s*[-*]\s+\*\*No new behavior:\*\*(.*)$")
SNAPSHOT_PREFIX = "studio-replay-"
ORPHAN_PATTERN = re.compile(rf"^{SNAPSHOT_PREFIX}(\d+)-")

RED = "red"
PASS_ON_BASE = "pass-on-base"
NO_TEST_CHANGES = "no-test-changes"
NOT_ASSESSED = "not-assessed"
NOT_RUN = "not-run"

HISTORY_AMBIGUOUS = "history-ambiguous"
CONFIG_CHANGED = "config-changed"
NO_RUNNER = "no-runner"
ADDED_AFTER_PIN = "added-after-pin"
DEPENDENCIES_CHANGED = "dependencies-changed"
CONTROL_NOT_GREEN = "control-not-green"
BASE_ERROR = "base-error"
ABSENT_ON_BASE = "absent-on-base"
SNAPSHOT_FAILED = "snapshot-failed"
DUPLICATE_IDENTITY = "duplicate-identity"
ALL_SKIPPED = "all-skipped"
REPORT_UNUSABLE = "report-unusable"
SETUP_FAILED = "setup-failed"
LINK_REFUSED = "link-refused"
SETUP_OUTPUT_LINES = 5

ADDED = "added"
EDITED = "edited"

CASE_RED = "red"
CASE_RED_ON_LOAD = "red_on_load"
CASE_PASSED_ON_BASE = "passed_on_base"
FAILING_OUTCOMES = {CASE_RED, CASE_RED_ON_LOAD}
VOUCH_IDENTITY = ("file", "pinned_blob", "runner", "classname", "name")

DEFAULT_TEST_NAMES = (
    "test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*_test.go",
    "*Test.cs", "*Tests.cs", "*Test.java", "*Tests.java", "*Test.kt",
)

DEPENDENCY_FILES = (
    "pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "Pipfile", "Pipfile.lock",
    "poetry.lock", "uv.lock", "package.json", "package-lock.json", "npm-shrinkwrap.json",
    "yarn.lock", "pnpm-lock.yaml",
)

FIXTURE_DIRECTORIES = ("fixtures", "__fixtures__", "testdata")
SYMBOLIC_LINK_MODE = "120000"
EXECUTABLE_MODE = "100755"

RUNNER_FOR_SUFFIX = {
    ".py": "pytest",
    ".js": "node",
    ".mjs": "node",
    ".cjs": "node",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".jsx": "JSX",
    ".cs": "C#",
    ".go": "Go",
    ".java": "Java",
    ".kt": "Kotlin",
}

PYTEST_ERROR_PHASES = (
    ("collection failure", "collection"),
    ("failed on setup", "setup"),
    ("failed on teardown", "teardown"),
)

NODE_FAILURE_PHASES = {
    "hookFailed": "hook",
    "cancelledByParent": "hook",
}
NODE_FILE_PROCESS_FAILURE = re.compile(r"cause: 'test failed',\s+exitCode:")
NODE_PROCESS_EXIT = "process-exit"
NODE_EXIT_OF_A_LOADING_ERROR = re.compile(r"cause: 'test failed',\s+exitCode: 1,\s+signal: null")
NODE_LOADING_ERROR = re.compile(
    r"^# (Error \[ERR_MODULE_NOT_FOUND\]: .+"
    r"|SyntaxError: The requested module .+ does not provide an export named .+"
    r"|Error: Cannot find module '.+)$",
    re.MULTILINE,
)
PYTEST_LOAD_PHASE = "collection"
PYTEST_NO_TESTS_EXIT_CODE = 5
LOAD_PHASE = "load"
STRICT_OUTCOME_CHILDREN = ("failure", "error", "skipped")
LOAD_PHASES = (PYTEST_LOAD_PHASE, LOAD_PHASE)
BODY_PHASE = "body"
UNKNOWN_PHASE = "unknown"
SNAPSHOT_TOOL_DIRECTORY = "node_modules/.bin/"
ENVIRONMENT_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
NODE_TAP_FAILURE = re.compile(r"^(\s*)not ok \d+ - (.*)$")

PASSED = "passed"
FAILED = "failed"
ERRORED = "error"
SKIPPED = "skipped"


class ReplayError(RuntimeError):
    pass


@dataclass
class Report:
    outcomes: dict = field(default_factory=dict)
    phases: dict = field(default_factory=dict)
    duplicates: list = field(default_factory=list)
    suite_errors: list = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)


class DeadlinePassed(Exception):
    pass


@dataclass
class RunResult:
    report: Report | None = None
    reason: str | None = None
    exit_code: int | None = None


def _git(root: Path, *arguments: str) -> str:
    return _git_bytes(root, *arguments).decode("utf-8", errors="surrogateescape")


def _git_bytes(root: Path, *arguments: str) -> bytes:
    completed = subprocess.run(["git", *arguments], cwd=str(root), capture_output=True)
    if completed.returncode != 0:
        why = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ReplayError(f"`git {' '.join(arguments)}` failed in {root}: {why}")
    return completed.stdout


def _short(sha: str | None) -> str | None:
    return None if sha is None else sha[:7]


def _unit_commit_pattern(unit_id: str) -> re.Pattern:
    return re.compile(rf"(writer|writer\(stuck\)|editor): {re.escape(unit_id)}(?![A-Za-z0-9_])")


def _is_unit_commit(subject: str, unit_id: str) -> bool:
    return _unit_commit_pattern(unit_id).match(subject) is not None


def _is_pin_candidate(subject: str, unit_id: str) -> bool:
    match = _unit_commit_pattern(unit_id).match(subject)
    return match is not None and match.group(1) == "writer"


def is_record_only_commit(root: Path, sha: str) -> bool:
    parents = _git(root, "rev-list", "--parents", "-1", sha).split()[1:]
    if len(parents) != 1:
        return False
    changed = _null_separated(
        _git(root, "diff-tree", "--no-commit-id", "--name-only", "--no-renames", "-r", "-z", sha)
    )
    return bool(changed) and all(path.startswith(gate_routes.COMMITTED_RECORD_PREFIXES) for path in changed)


def only_record_commits_since(root: Path, sha: str) -> bool:
    try:
        missing_from_head = _git(root, "rev-list", f"HEAD..{sha}").split()
        later = _git(root, "rev-list", f"{sha}..HEAD").split()
        return not missing_from_head and all(is_record_only_commit(root, commit) for commit in later)
    except ReplayError:
        return False


def find_unit_base(root: Path, base_sha: str, unit_id: str) -> str:
    current = _git(root, "rev-parse", "--verify", f"{base_sha}^{{commit}}").strip()
    while True:
        parents, _, subject = _git(root, "log", "-1", "--format=%P%x00%s", current).rstrip("\n").partition("\0")
        if not parents.split():
            return current
        if not _is_unit_commit(subject, unit_id) and not is_record_only_commit(root, current):
            return current
        current = parents.split()[0]


def find_pin(root: Path, unit_base: str, unit_id: str) -> tuple[str | None, str | None]:
    listing = _git(root, "log", "--first-parent", "--format=%H%x00%P%x00%s", f"{unit_base}..HEAD")
    commits = [line.split("\0") for line in listing.splitlines() if line]
    if not commits:
        return None, f"{HISTORY_AMBIGUOUS}: no commit follows the unit base {_short(unit_base)}"
    for sha, parents, subject in commits:
        if len(parents.split()) != 1:
            return None, f"{HISTORY_AMBIGUOUS}: {_short(sha)} is a merge in the unit's chain"
        if not _is_unit_commit(subject, unit_id) and not is_record_only_commit(root, sha):
            return None, f"{HISTORY_AMBIGUOUS}: {_short(sha)} `{subject}` is not one of this unit's commits"
    if commits[-1][1].split()[0] != unit_base:
        return None, f"{HISTORY_AMBIGUOUS}: the chain to HEAD does not start at the unit base {_short(unit_base)}"
    writers = [sha for sha, _, subject in commits if _is_pin_candidate(subject, unit_id)]
    if not writers:
        return None, f"{HISTORY_AMBIGUOUS}: the chain holds no `writer: {unit_id}` commit"
    return writers[-1], None


def _valid_text_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(entry, str) and entry for entry in value)


def load_presets() -> dict:
    with open(PRESETS_PATH, "rb") as handle:
        return tomllib.load(handle)


def _valid_cwd(cwd: object) -> bool:
    return isinstance(cwd, str) and not (cwd.startswith("/") or ".." in PurePosixPath(cwd).parts)


def _valid_timeout(timeout: object) -> bool:
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        return False
    return 1 <= timeout <= LONGEST_TIMEOUT_SECONDS


def _preset_for(name: str, table: dict, presets: dict) -> tuple[dict, str | None]:
    preset_name = table.get("preset")
    if preset_name is None and name in PRESETS_INHERITED_BY_NAME:
        preset_name = name
    if preset_name is None:
        return {}, None
    if not isinstance(preset_name, str) or preset_name not in presets:
        return {}, f"unknown preset {preset_name}; Studio ships {', '.join(sorted(presets))}"
    return presets[preset_name], None


def _why_not_usable(merged: dict) -> str | None:
    if not _valid_text_list(merged.get("argv")):
        return "argv is required and must be a list of words"
    if merged["args"] != [] and not _valid_text_list(merged["args"]):
        return "args must be a list of words"
    setup = merged["setup"]
    if not isinstance(setup, list) or not all(_valid_text_list(command) for command in setup):
        return "setup must be a list of commands, each a list of words"
    if merged["link"] != [] and not _valid_text_list(merged["link"]):
        return "link must be a list of paths"
    setup_words = [word for command in setup for word in command]
    if any("{report}" in word for word in setup_words):
        return "setup cannot contain {report}"
    if any("\0" in word for word in [*setup_words, *merged["link"]]):
        return "setup and link cannot contain a null character"
    if not _valid_cwd(merged["cwd"]):
        return "cwd must be a relative path with no .."
    if merged.get("report") not in DIALECTS:
        return f"report must be one of {', '.join(DIALECTS)}"
    if not _valid_timeout(merged["timeout_seconds"]):
        return f"timeout_seconds must be a whole number from 1 to {LONGEST_TIMEOUT_SECONDS}"
    words = [*merged["argv"], *merged["args"]]
    if any("\0" in word for word in words):
        return "argv and args cannot contain a null character"
    if "\0" in merged["cwd"]:
        return "cwd cannot contain a null character"
    for placeholder in ("{file}", "{report}"):
        if not any(placeholder in word for word in words):
            return f"argv and args together must contain {placeholder}"
    return None


def resolve_runner(name: str, table: dict, presets: dict) -> dict | None:
    if not _valid_text_list(table.get("files")):
        return None
    unusable = {"files": table["files"]}
    unknown = sorted(field_name for field_name in table if field_name not in RUNNER_FIELDS)
    if unknown:
        return {**unusable, "unusable": f"unknown field {', '.join(unknown)}"}
    preset, why = _preset_for(name, table, presets)
    if why is not None:
        return {**unusable, "unusable": why}
    defaults = {"args": [], "cwd": "", "setup": [], "link": [], "timeout_seconds": DEFAULT_TIMEOUT_SECONDS}
    merged = {**defaults, **preset, **table}
    why = _why_not_usable(merged)
    if why is not None:
        return {**unusable, "unusable": why}
    return {
        "files": merged["files"], "argv": merged["argv"], "args": merged["args"], "cwd": merged["cwd"],
        "report": merged["report"], "setup": merged["setup"], "link": merged["link"],
        "timeout_seconds": merged["timeout_seconds"], "unusable": None,
    }


def read_replay_config(root: Path, record: dict, unit_base: str) -> dict:
    gate_config = record.get("gate_config")
    if gate_config is None:
        return {"runners": {}, "test_files": [], "changed": False, "gate_config": None}
    try:
        with open(root / gate_config, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    runners, test_files = parse_replay_tables(data)
    try:
        changed = gate_routes.config_changed(root, unit_base, gate_config, record.get("gate_config_sha256"))
    except gate_routes.RoutesError as error:
        raise ReplayError(str(error)) from error
    return {"runners": runners, "test_files": test_files, "changed": changed, "gate_config": gate_config}


def parse_replay_tables(data: dict) -> tuple[dict, list]:
    gate = data.get("gate", {})
    replay_table = gate.get("replay", {}) if isinstance(gate, dict) else {}
    if not isinstance(replay_table, dict):
        replay_table = {}
    presets = load_presets()
    runners = {}
    for name, table in replay_table.items():
        if not isinstance(table, dict):
            continue
        runner = resolve_runner(name, table, presets)
        if runner is not None:
            runners[name] = runner
    test_files = replay_table.get("test_files", [])
    if not _valid_text_list(test_files):
        test_files = []
    return runners, test_files


def recognize(path: str, config: dict) -> dict | None:
    for name, runner in config["runners"].items():
        for pattern in runner["files"]:
            if fnmatch.fnmatchcase(path, pattern):
                return {"pattern": pattern, "matched_by": f"gate.replay.{name}", "runner": name}
    for pattern in config["test_files"]:
        if fnmatch.fnmatchcase(path, pattern):
            return {"pattern": pattern, "matched_by": "gate.replay.test_files", "runner": None}
    base_name = PurePosixPath(path).name
    for pattern in DEFAULT_TEST_NAMES:
        if fnmatch.fnmatchcase(base_name, pattern):
            return {"pattern": pattern, "matched_by": "default", "runner": None}
    return None


def _no_runner_reason(path: str, pattern: str) -> str:
    needed = RUNNER_FOR_SUFFIX.get(PurePosixPath(path).suffix)
    if needed in load_presets():
        return (
            f"{NO_RUNNER}: matches {pattern}; needs a {needed} runner, which Studio supports: "
            f"add a [gate.replay.{needed}] table whose files cover it"
        )
    kind = "runner for its file type" if needed is None else f"{needed} runner"
    return (
        f"{NO_RUNNER}: matches {pattern}; needs a {kind}, which Studio ships no preset for: "
        "add a [gate.replay.<name>] table that runs it and writes a junit report"
    )


def _null_separated(text: str) -> list[str]:
    return [entry for entry in text.split("\0") if entry]


def _changed_paths(root: Path, commit: str, diff_filter: str = "AMT") -> list[str]:
    candidates = set(_null_separated(
        _git(root, "diff", "--name-only", "--no-renames", f"--diff-filter={diff_filter}", "-z", commit, "--")
    ))
    candidates.update(_null_separated(_git(root, "ls-files", "--others", "--exclude-standard", "-z")))
    return sorted(path for path in candidates if not path.startswith(gate_routes.RUN_RECORD_PREFIXES))


def eligible_files(root: Path, unit_base: str, config: dict) -> list[dict]:
    matches = {}
    for path in _changed_paths(root, unit_base):
        recognized = recognize(path, config)
        if recognized is not None:
            matches[path] = recognized
    at_base = _tree_blobs(root, unit_base, list(matches))
    return [
        {"path": path, "kind": EDITED if path in at_base else ADDED, **recognized}
        for path, recognized in matches.items()
    ]


def _tree_blobs(root: Path, commit: str, paths: list[str]) -> dict:
    if not paths:
        return {}
    listing = _git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", commit, "--", *paths)
    blobs = {}
    for entry in _null_separated(listing):
        meta, _, path = entry.partition("\t")
        blobs[path] = meta.split()[2]
    return blobs


def pinned_changes(root: Path, pin: str, config: dict, test_data: dict) -> list[dict]:
    changes = [
        {"path": path, "change": "changed" if os.path.lexists(root / path) else "gone"}
        for path in _changed_paths(root, pin, "AMDT") if recognize(path, config) is not None or path in test_data
    ]
    return sorted(changes, key=lambda entry: entry["change"])


def _is_inside_fixture_directory(path: str) -> bool:
    return any(directory in FIXTURE_DIRECTORIES for directory in PurePosixPath(path).parts[:-1])


def pinned_test_data(root: Path, unit_base: str, pin: str, config: dict) -> dict:
    changed = _null_separated(
        _git(root, "diff", "--name-only", "--no-renames", "--diff-filter=AMT", "-z", unit_base, pin, "--")
    )
    candidates = [
        path for path in changed if _is_inside_fixture_directory(path) and recognize(path, config) is None
    ]
    if not candidates:
        return {}
    listing = _git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", pin, "--", *candidates)
    pinned = {}
    for entry in _null_separated(listing):
        meta, _, path = entry.partition("\t")
        mode, object_type, object_id = meta.split()
        if object_type == "blob":
            pinned[path] = {"mode": mode, "blob": object_id}
    return pinned


def _is_dependency_manifest(path: str) -> bool:
    manifest = PurePosixPath(path)
    if _is_inside_fixture_directory(path):
        return False
    return any(fnmatch.fnmatchcase(manifest.name, pattern) for pattern in DEPENDENCY_FILES)


def dependency_changes(root: Path, unit_base: str, pin: str) -> list[str]:
    changed = _null_separated(_git(root, "diff", "--name-only", "--no-renames", "-z", unit_base, pin, "--"))
    return [path for path in changed if _is_dependency_manifest(path)]


def delivered_dependency_changes(root: Path, unit_base: str) -> list[str]:
    return [path for path in _changed_paths(root, unit_base, "AMDT") if _is_dependency_manifest(path)]


def _is_tracked(root: Path, commit: str | None, path: str) -> bool:
    if commit is None:
        return bool(_git(root, "--literal-pathspecs", "ls-files", "-z", "--", path))
    return bool(_git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", "--name-only", commit, "--", path))


def link_refusal(root: Path, runner: dict, revisions: list[tuple[str, str | None]]) -> str | None:
    for link in runner["link"]:
        link_path = PurePosixPath(link)
        if link_path.is_absolute():
            return f"{LINK_REFUSED}: {link} is an absolute path"
        if ".." in link_path.parts:
            return f"{LINK_REFUSED}: {link} holds .."
        repository_path = (PurePosixPath(runner["cwd"]) / link_path).as_posix()
        for label, commit in revisions:
            if _is_tracked(root, commit, repository_path):
                return f"{LINK_REFUSED}: {repository_path} has tracked content {label}"
        source = root / repository_path
        if source.is_symlink() or not source.is_dir():
            return f"{LINK_REFUSED}: the checkout has no folder {repository_path}"
    return None


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def find_orphans(root: Path) -> list[dict]:
    listing = _git(root, "worktree", "list", "--porcelain", "-z")
    orphans = []
    for line in _null_separated(listing):
        if not line.startswith("worktree "):
            continue
        tree = Path(line[len("worktree "):])
        match = ORPHAN_PATTERN.match(tree.parent.name)
        if tree.name != "tree" or match is None:
            continue
        pid = int(match.group(1))
        if pid == os.getpid() or _process_alive(pid):
            continue
        command = (
            shlex.join(["git", "-C", str(root), "worktree", "remove", "--force", str(tree)])
            + " && "
            + shlex.join(["rm", "-rf", str(tree.parent)])
        )
        orphans.append({"path": str(tree.parent), "command": command})
    return orphans


def tap_path(report_path: Path) -> Path:
    return report_path.with_name(report_path.name + ".tap")


def runner_command(runner: dict, target: str, report_path: Path) -> list[str]:
    replacements = {"{file}": target, "{report}": str(report_path), "{studio}": str(STUDIO_SOURCE)}
    return [
        REPLAY_PLACEHOLDERS.sub(lambda match: replacements[match.group()], word)
        for word in [*runner["argv"], *runner["args"]]
    ]


def snapshot_tool(runner: dict) -> str | None:
    words = list(runner["argv"])
    if words[0] == "env":
        words = words[1:]
        while words and ENVIRONMENT_ASSIGNMENT.match(words[0]):
            words = words[1:]
    if words and words[0].startswith(SNAPSHOT_TOOL_DIRECTORY):
        return words[0]
    return None


def _run_environment(scratch: Path) -> dict:
    environment = {name: value for name, value in os.environ.items() if name not in ("PYTHONPATH", "NODE_PATH")}
    temporary = scratch / "tmp"
    temporary.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        environment[name] = str(temporary)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPYCACHEPREFIX"] = str(scratch / "pycache")
    return environment


def _pytest_outcome(case: ElementTree.Element) -> tuple[str, str | None]:
    error = case.find("error")
    if error is not None:
        message = error.get("message", "")
        for marker, phase in PYTEST_ERROR_PHASES:
            if message.startswith(marker):
                return ERRORED, phase
        return ERRORED, "error"
    if case.find("failure") is not None:
        return FAILED, None
    if case.find("skipped") is not None:
        return SKIPPED, None
    return PASSED, None


def _node_outcome(case: ElementTree.Element, loading_diagnostic: str | None) -> tuple[str, str | None]:
    failure = case.find("failure")
    if failure is not None:
        failure_type = failure.get("type", "")
        if failure_type == "testCodeFailure":
            failure_text = failure.text or ""
            if NODE_FILE_PROCESS_FAILURE.search(failure_text):
                if loading_diagnostic and NODE_EXIT_OF_A_LOADING_ERROR.search(failure_text):
                    return ERRORED, LOAD_PHASE
                return ERRORED, NODE_PROCESS_EXIT
            return FAILED, None
        return ERRORED, NODE_FAILURE_PHASES.get(failure_type, failure_type or "unknown")
    if case.find("error") is not None:
        return ERRORED, "error"
    if case.find("skipped") is not None:
        return SKIPPED, None
    return PASSED, None


def _tap_fields(lines: list[str], start: int, indent: str) -> dict:
    fields = {}
    if start >= len(lines) or lines[start] != f"{indent}---":
        return fields
    for line in lines[start + 1:]:
        if line == f"{indent}...":
            break
        entry = line.removeprefix(indent)
        if entry == line or entry.startswith(" "):
            continue
        key, separator, value = entry.partition(": ")
        if separator:
            fields[key] = value.strip("'")
    return fields


def _pytest_diagnostic(error: ElementTree.Element) -> str:
    lines = [line.strip() for line in (error.text or "").splitlines() if line.strip()]
    raised = [line[1:].strip() for line in lines if line.startswith("E ")]
    if raised:
        return raised[-1]
    if lines:
        return lines[-1]
    return error.get("message", "")


def _node_suite_errors(tap_text: str) -> list[str]:
    lines = tap_text.splitlines()
    errors = []
    for index, line in enumerate(lines):
        failure = NODE_TAP_FAILURE.match(line)
        if failure is None:
            continue
        fields = _tap_fields(lines, index + 1, failure.group(1) + "  ")
        failure_type = fields.get("failureType", "")
        if fields.get("type") == "suite" and failure_type != "subtestsFailed":
            phase = NODE_FAILURE_PHASES.get(failure_type, failure_type or "unknown")
            errors.append(f"{phase} in {failure.group(2)}")
    return errors


def case_name(identity: tuple[str, str]) -> str:
    classname, name = identity
    return f"{classname}::{name}" if classname else name


def _strict_diagnostic(error: ElementTree.Element) -> str:
    message = error.get("message", "")
    if message:
        return message
    lines = [line.strip() for line in (error.text or "").splitlines() if line.strip()]
    if lines:
        return lines[-1]
    return ""


def _strict_outcome(outcome_children: list) -> tuple[str, str | None]:
    if not outcome_children:
        return PASSED, None
    child = outcome_children[0]
    if child.tag == "failure":
        return FAILED, None
    if child.tag == "skipped":
        return SKIPPED, None
    if child.get("type") == "load":
        return ERRORED, LOAD_PHASE
    return ERRORED, "error"


def _read_strict_junit(root: ElementTree.Element) -> RunResult:
    if root.tag not in ("testsuite", "testsuites"):
        return RunResult(reason=(
            f"{REPORT_UNUSABLE}: the root element <{root.tag}> breaks the rule that the root is "
            "testsuites or testsuite"
        ))
    report = Report()
    for position, case in enumerate(root.iter("testcase"), start=1):
        identity = (case.get("classname", ""), case.get("name", ""))
        label = f'testcase {position} (classname "{identity[0]}", name "{identity[1]}")'
        if not identity[0] or not identity[1]:
            return RunResult(reason=(
                f"{REPORT_UNUSABLE}: {label} breaks the rule that every testcase has a non-empty "
                "classname and name"
            ))
        if identity in report.outcomes:
            return RunResult(reason=(
                f"{REPORT_UNUSABLE}: {label} breaks the rule that classname and name are unique as a pair"
            ))
        outcome_children = [child for child in case if child.tag in STRICT_OUTCOME_CHILDREN]
        if len(outcome_children) > 1:
            found = ", ".join(child.tag for child in outcome_children)
            return RunResult(reason=(
                f"{REPORT_UNUSABLE}: {label} breaks the rule that a testcase has at most one outcome child "
                f"(it has {found})"
            ))
        outcome, phase = _strict_outcome(outcome_children)
        if phase == LOAD_PHASE:
            report.diagnostics[identity] = _strict_diagnostic(outcome_children[0])
        report.outcomes[identity] = outcome
        report.phases[identity] = phase
    return RunResult(report=report)


def _phases_case(case: object) -> tuple[tuple[str, str], str, str | None] | None:
    if not isinstance(case, dict):
        return None
    classname, name, outcome = case.get("classname"), case.get("name"), case.get("outcome")
    if not isinstance(classname, str) or not isinstance(name, str) or not name:
        return None
    identity = (classname, name)
    if outcome in (PASSED, SKIPPED):
        return identity, outcome, None
    if outcome != FAILED:
        return None
    phase = case.get("phase")
    if phase == BODY_PHASE:
        return identity, FAILED, None
    if not isinstance(phase, str) or not phase or phase in LOAD_PHASES:
        phase = UNKNOWN_PHASE
    return identity, ERRORED, phase


def _run_error(text: str) -> str:
    lines = text.strip().splitlines()
    return f"run error ({lines[0] if lines else 'no message'})"


def _read_studio_phases(report_path: Path, target: str) -> RunResult:
    try:
        document = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report is not readable JSON ({error})")
    files = document.get("files") if isinstance(document, dict) else None
    if not isinstance(files, list):
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report has no files list")
    run_errors = document.get("errors", [])
    if not isinstance(run_errors, list) or not all(isinstance(error, str) for error in run_errors):
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report's errors is not a list of text")
    report = Report()
    report.suite_errors = [_run_error(error) for error in run_errors]
    for position, entry in enumerate(files, start=1):
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            return RunResult(reason=f"{REPORT_UNUSABLE}: file {position} of the report has no path")
        cases = entry.get("cases", [])
        load_error = entry.get("load_error")
        if not isinstance(cases, list) or not (load_error is None or isinstance(load_error, str)):
            return RunResult(reason=(
                f"{REPORT_UNUSABLE}: {entry['path']} breaks the rule that cases is a list and load_error is "
                "text or null"
            ))
        if entry["path"] != target:
            continue
        if load_error is not None:
            identity = (target, LOAD_PHASE)
            report.outcomes[identity] = ERRORED
            report.phases[identity] = LOAD_PHASE
            report.diagnostics[identity] = load_error
        for case_position, case in enumerate(cases, start=1):
            read = _phases_case(case)
            if read is None:
                return RunResult(reason=(
                    f"{REPORT_UNUSABLE}: case {case_position} of {target} breaks the rule that a case has a "
                    "text classname, a non-empty name and an outcome of passed, failed or skipped"
                ))
            identity, outcome, phase = read
            if identity in report.outcomes:
                report.duplicates.append(case_name(identity))
            report.outcomes[identity] = outcome
            report.phases[identity] = phase
    return RunResult(report=report)


def read_report(report_path: Path, dialect: str, target: str = "") -> RunResult:
    if not report_path.is_file():
        return RunResult(reason=f"{REPORT_UNUSABLE}: the runner wrote no report")
    if dialect == PHASES_DIALECT:
        return _read_studio_phases(report_path, target)
    try:
        document = ElementTree.parse(report_path)
    except (ElementTree.ParseError, LookupError, ValueError) as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report is not readable XML ({error})")
    except OSError as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report could not be read ({error})")
    if dialect == STRICT_DIALECT:
        return _read_strict_junit(document.getroot())
    if document.getroot().tag not in ("testsuite", "testsuites"):
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report is not JUnit XML")
    report = Report()
    loading_diagnostic = None
    if dialect == NODE_DIALECT:
        node_tap_path = tap_path(report_path)
        if not node_tap_path.is_file():
            return RunResult(reason=f"{REPORT_UNUSABLE}: the runner wrote no TAP report")
        tap_text = node_tap_path.read_text(encoding="utf-8", errors="replace")
        report.suite_errors = _node_suite_errors(tap_text)
        loading_error = NODE_LOADING_ERROR.search(tap_text)
        if loading_error is not None:
            loading_diagnostic = loading_error.group(1)
    for case in document.getroot().iter("testcase"):
        identity = (case.get("classname", ""), case.get("name", ""))
        if identity in report.outcomes:
            report.duplicates.append(case_name(identity))
        if dialect == PYTEST_DIALECT:
            outcome, phase = _pytest_outcome(case)
            if phase == PYTEST_LOAD_PHASE:
                report.diagnostics[identity] = _pytest_diagnostic(case.find("error"))
        else:
            outcome, phase = _node_outcome(case, loading_diagnostic)
            if phase == LOAD_PHASE and loading_diagnostic is not None:
                report.diagnostics[identity] = loading_diagnostic
        report.outcomes[identity] = outcome
        report.phases[identity] = phase
    return RunResult(report=report)


def _stop_at(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise DeadlinePassed


def _run_until(argv: list[str], working_directory: Path, environment: dict, log: Path, deadline: float) -> int:
    with open(log, "wb") as output:
        _stop_at(deadline)
        process = subprocess.Popen(
            argv, cwd=str(working_directory), env=environment, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            return process.wait(timeout=max(deadline - time.monotonic(), 0))
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise DeadlinePassed from None


def _last_lines(log: Path) -> str:
    lines = [line.strip() for line in log.read_text(encoding="utf-8", errors="replace").splitlines()]
    return " | ".join([line for line in lines if line][-SETUP_OUTPUT_LINES:])


def _copy_command(source: Path, destination: Path) -> list[str]:
    if sys.platform == "darwin":
        return ["cp", "-c", "-R", "-P", str(source), str(destination)]
    return ["cp", "-R", "-P", "--reflink=auto", str(source), str(destination)]


def _link_target(tree: Path, link: Path, resolving: set[Path], deadline: float) -> Path:
    _stop_at(deadline)
    if link in resolving:
        raise OSError(f"symbolic link cycle at {link}")
    link_text = os.readlink(link)
    shown = link.relative_to(tree)
    if os.path.isabs(link_text):
        raise ValueError(f"{shown} is an absolute link")
    resolving = resolving | {link}
    target = link.parent
    for part in link_text.split("/"):
        if not target.is_dir():
            raise NotADirectoryError(target)
        if part == "..":
            if target == tree:
                raise ValueError(f"{shown} is a link that leaves the snapshot")
            target = target.parent
        elif part and part != ".":
            target = target / part
            if target.is_symlink():
                target = _link_target(tree, target, resolving, deadline)
    return target


def _unsafe_entry(tree: Path, copied: list[Path], deadline: float) -> str | None:
    visited = set()
    pending = list(copied)
    while pending:
        _stop_at(deadline)
        directory = pending.pop()
        resolved = os.path.realpath(directory)
        if resolved in visited:
            continue
        visited.add(resolved)
        with os.scandir(directory) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        for entry in entries:
            _stop_at(deadline)
            shown = os.path.relpath(entry.path, tree)
            if entry.is_symlink():
                link = Path(entry.path)
                try:
                    target = _link_target(tree, link, set(), deadline)
                    mode = link.stat().st_mode
                except ValueError as error:
                    return str(error)
                except (OSError, RecursionError):
                    return f"{shown} is a link that dangles or loops"
                if stat.S_ISDIR(mode):
                    pending.append(target)
                elif not stat.S_ISREG(mode):
                    return f"{shown} links to something that is not a regular file or folder"
            elif entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))
            elif not entry.is_file(follow_symlinks=False):
                return f"{shown} is not a regular file, folder or link"
    return None


def _copy_links(
    root: Path, tree: Path, working_directory: Path, scratch: Path, runner: dict, environment: dict, deadline: float,
) -> str | None:
    copied = []
    for number, link in enumerate(runner["link"]):
        destination = working_directory / link
        parents = destination.relative_to(tree).parents
        if any((tree / parent).is_symlink() for parent in reversed(parents)):
            return f"{LINK_REFUSED}: {link} sits behind a symbolic link in the snapshot"
        if os.path.lexists(destination):
            return f"{LINK_REFUSED}: {link} already exists in the snapshot"
        destination.parent.mkdir(parents=True, exist_ok=True)
        log = scratch / f"copy-{number}.log"
        command = _copy_command(root / runner["cwd"] / link, destination)
        if _run_until(command, tree, environment, log, deadline) != 0:
            return f"{LINK_REFUSED}: {link} could not be copied: {_last_lines(log)}"
        copied.append(destination)
    unsafe = _unsafe_entry(tree, copied, deadline)
    if unsafe is not None:
        return f"{LINK_REFUSED}: {unsafe}"
    return None


def _run_setup(
    working_directory: Path, scratch: Path, runner: dict, target: str, environment: dict, deadline: float,
) -> str | None:
    for number, words in enumerate(runner["setup"]):
        command = [word.replace("{file}", target) for word in words]
        log = scratch / f"setup-{number}.log"
        try:
            returncode = _run_until(command, working_directory, environment, log, deadline)
        except OSError as error:
            return f"{SETUP_FAILED}: `{shlex.join(command)}` could not start ({error})"
        if returncode < 0:
            return f"{SETUP_FAILED}: `{shlex.join(command)}` was killed by signal {-returncode}: {_last_lines(log)}"
        if returncode != 0:
            return f"{SETUP_FAILED}: `{shlex.join(command)}` exited {returncode}: {_last_lines(log)}"
    return None


def _execute(root: Path, tree: Path, scratch: Path, runner: dict, path: str, deadline: float) -> RunResult:
    working_directory = tree / runner["cwd"]
    test_file = tree / path
    environment = _run_environment(scratch)
    refusal = _copy_links(root, tree, working_directory, scratch, runner, environment, deadline)
    if refusal is not None:
        return RunResult(reason=refusal)
    if not working_directory.resolve().is_relative_to(tree) or not test_file.resolve().is_relative_to(tree):
        return RunResult(reason=f"{SNAPSHOT_FAILED}: the runner's directory or test file resolves outside the snapshot")
    target = os.path.relpath(test_file, working_directory)
    failure = _run_setup(working_directory, scratch, runner, target, environment, deadline)
    if failure is not None:
        return RunResult(reason=failure)
    tool = snapshot_tool(runner)
    if tool is not None and not (working_directory / tool).is_file():
        return RunResult(reason=f"{NO_RUNNER}: {PurePosixPath(tool).name} is not installed in the snapshot")
    report_path = Path(tempfile.mkdtemp(prefix="report-", dir=str(scratch.parent))) / "report.xml"
    argv = runner_command(runner, target, report_path)
    try:
        returncode = _run_until(argv, working_directory, environment, scratch / "output.log", deadline)
    except OSError as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: `{shlex.join(argv)}` could not start ({error})")
    if returncode < 0:
        return RunResult(reason=f"{REPORT_UNUSABLE}: killed by signal {-returncode}")
    result = read_report(report_path, runner["report"], target)
    result.exit_code = returncode
    return result


def _snapshot_name(unit_id: str) -> str:
    return f"{SNAPSHOT_PREFIX}{os.getpid()}-{re.sub(r'[^A-Za-z0-9_]', '_', unit_id)}-"


def _write_pinned_file(destination: Path, content: bytes, mode: str | None) -> None:
    if mode == SYMBOLIC_LINK_MODE:
        destination.unlink(missing_ok=True)
        destination.symlink_to(os.fsdecode(content))
        return
    destination.write_bytes(content)
    if mode is not None:
        destination.chmod(0o755 if mode == EXECUTABLE_MODE else 0o644)


def run_in_snapshot(
    root: Path, commit: str, overlay: dict, runner: dict, path: str, unit_id: str, scratch_root: Path,
    modes: dict | None = None,
) -> RunResult:
    modes = modes or {}
    deadline = time.monotonic() + runner["timeout_seconds"]
    try:
        parent = Path(tempfile.mkdtemp(prefix=_snapshot_name(unit_id), dir=str(scratch_root)))
    except OSError as error:
        return RunResult(reason=f"{SNAPSHOT_FAILED}: no temporary directory under {scratch_root} ({error})")
    tree = parent / "tree"
    scratch = parent / "scratch"
    added = False
    try:
        tree = tree.resolve()
        completed = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", "--quiet", str(tree), commit],
            cwd=str(root), capture_output=True, text=True,
        )
        if completed.returncode != 0:
            return RunResult(reason=f"{SNAPSHOT_FAILED}: `git worktree add` at {_short(commit)}: {completed.stderr.strip()}")
        added = True
        try:
            for overlay_path, content in overlay.items():
                relative_path = Path(overlay_path)
                prefixes = [*reversed(relative_path.parents), relative_path]
                if any((tree / prefix).is_symlink() for prefix in prefixes):
                    return RunResult(reason=f"{SNAPSHOT_FAILED}: {overlay_path} crosses a symbolic link on base")
                destination = tree / relative_path
                destination.parent.mkdir(parents=True, exist_ok=True)
                _write_pinned_file(destination, content, modes.get(overlay_path))
        except OSError as error:
            return RunResult(reason=f"{SNAPSHOT_FAILED}: could not copy pinned file {overlay_path} ({error})")
        scratch.mkdir()
        try:
            return _execute(root, tree, scratch, runner, path, deadline)
        except DeadlinePassed:
            return RunResult(reason=f"{REPORT_UNUSABLE}: timed out after {runner['timeout_seconds']} seconds")
    finally:
        if added:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(tree)], cwd=str(root), capture_output=True,
            )
        shutil.rmtree(parent, ignore_errors=True)


def _names(identities) -> list[str]:
    return sorted(case_name(identity) for identity in identities)


def _control_reason(control: RunResult) -> tuple[set | None, str | None]:
    if control.reason is not None:
        return None, control.reason
    report = control.report
    if report.duplicates:
        return None, f"{DUPLICATE_IDENTITY}: at the pin, {', '.join(sorted(set(report.duplicates)))}"
    broken = [identity for identity, outcome in report.outcomes.items() if outcome in (FAILED, ERRORED)]
    if broken:
        return None, f"{CONTROL_NOT_GREEN}: at the pin, {', '.join(_names(broken))} did not pass"
    if report.suite_errors:
        return None, f"{CONTROL_NOT_GREEN}: at the pin, {', '.join(sorted(report.suite_errors))} failed"
    passed = {identity for identity, outcome in report.outcomes.items() if outcome == PASSED}
    if not passed:
        if report.outcomes:
            return None, f"{ALL_SKIPPED}: at the pin, every case was skipped"
        return None, f"{CONTROL_NOT_GREEN}: at the pin, no case ran"
    return passed, None


def _base_errors(report: Report, proof: set) -> list[str]:
    errors = list(report.suite_errors)
    for identity, outcome in report.outcomes.items():
        phase = report.phases[identity]
        if outcome == ERRORED:
            errors.append(f"{phase} in {case_name(identity)}")
        elif outcome == SKIPPED and identity in proof:
            errors.append(f"skip in {case_name(identity)}")
    return errors


def _load_failure(report: Report, proof: set) -> dict | None:
    if len(report.outcomes) != 1 or report.suite_errors:
        return None
    (identity, outcome), = report.outcomes.items()
    phase = report.phases[identity]
    if outcome != ERRORED or phase not in LOAD_PHASES or identity in proof:
        return None
    return {"phase": phase, "diagnostic": report.diagnostics.get(identity, "")}


def _case_listing(proof: set, outcome_of) -> list[dict]:
    return [
        {"classname": identity[0], "name": identity[1], "outcome": outcome_of(identity)}
        for identity in sorted(proof, key=case_name)
    ]


def assess_added(entry: dict, context: dict) -> dict:
    root, runner = context["root"], context["config"]["runners"][entry["runner"]]
    control = run_in_snapshot(
        root, context["pin"], {}, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    proof, reason = _control_reason(control)
    if reason is not None:
        return {"reason": reason}
    return _assess_on_base(entry, context, proof)


def _assess_on_base(entry: dict, context: dict, proof: set) -> dict:
    root, runner = context["root"], context["config"]["runners"][entry["runner"]]
    base = run_in_snapshot(
        root, context["unit_base"], {**context["test_data"], **context["overlay"]}, runner, entry["path"],
        context["unit_id"], context["scratch_root"], modes=context["test_data_modes"],
    )
    if base.reason is not None:
        return {"reason": base.reason}
    report = base.report
    if report.duplicates:
        return {"reason": f"{DUPLICATE_IDENTITY}: on base, {', '.join(sorted(set(report.duplicates)))}"}
    load_failure = _load_failure(report, proof)
    if load_failure is not None:
        return {"cases": _case_listing(proof, lambda identity: CASE_RED_ON_LOAD), "load_failure": load_failure}
    errors = _base_errors(report, proof)
    if errors:
        return {"reason": f"{BASE_ERROR}: {'; '.join(sorted(errors))}"}
    absent = proof - set(report.outcomes)
    if absent:
        return {"reason": f"{ABSENT_ON_BASE}: {', '.join(_names(absent))}"}
    outcome_names = {FAILED: CASE_RED, PASSED: CASE_PASSED_ON_BASE}
    return {"cases": _case_listing(proof, lambda identity: outcome_names[report.outcomes[identity]])}


def assess_edited(entry: dict, context: dict) -> dict:
    root, runner = context["root"], context["config"]["runners"][entry["runner"]]
    before = run_in_snapshot(
        root, context["unit_base"], {}, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    if before.reason is not None:
        return {"reason": before.reason}
    control = run_in_snapshot(
        root, context["pin"], {}, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    if control.reason is not None:
        return {"reason": control.reason}
    for label, result in (("on base", before), ("at the pin", control)):
        if result.report.duplicates:
            return {"reason": f"{DUPLICATE_IDENTITY}: {label}, {', '.join(sorted(set(result.report.duplicates)))}"}
    before_errors = _base_errors(before.report, set())
    if before_errors:
        return {"reason": f"{BASE_ERROR}: before the unit, {'; '.join(sorted(before_errors))}"}
    new_identities = set(control.report.outcomes) - set(before.report.outcomes)
    new_cases = _names(new_identities)
    if not new_identities:
        return {"new_cases": new_cases}
    proof, reason = _control_reason(control)
    if reason is not None:
        return {"new_cases": new_cases, "reason": reason}
    new_proof = proof & new_identities
    if not new_proof:
        return {"new_cases": new_cases, "reason": f"{ALL_SKIPPED}: at the pin, every new case was skipped"}
    return {"new_cases": new_cases, **_assess_on_base(entry, context, new_proof)}


def _reason_before_running(entry: dict, context: dict) -> str | None:
    config = context["config"]
    if config["changed"]:
        return (
            f"{CONFIG_CHANGED}: {config['gate_config']} changed since {_short(context['unit_base'])}, "
            "so its replay tables run nothing"
        )
    if context["pin"] is None:
        return context["history"]
    if entry["kind"] == ADDED and entry["path"] not in context["overlay"]:
        return f"{ADDED_AFTER_PIN}: the pin {_short(context['pin'])} does not hold it"
    if entry["runner"] is None:
        return _no_runner_reason(entry["path"], entry["pattern"])
    runner = config["runners"][entry["runner"]]
    unusable = runner["unusable"]
    if unusable is not None:
        return f"{NO_RUNNER}: [gate.replay.{entry['runner']}] is not usable: {unusable}"
    if context["dependencies"]:
        return f"{DEPENDENCIES_CHANGED}: {', '.join(context['dependencies'])} changed between the unit base and the pin"
    if not runner["link"]:
        return None
    if context["delivered_dependencies"]:
        return (
            f"{DEPENDENCIES_CHANGED}: {', '.join(context['delivered_dependencies'])} changed between the unit base "
            "and the delivered tree, which the copied folders come from"
        )
    revisions = [
        (f"at the unit base {_short(context['unit_base'])}", context["unit_base"]),
        (f"at the pin {_short(context['pin'])}", context["pin"]),
        ("in the delivered tree", "HEAD"),
        ("in the delivered tree", None),
    ]
    return link_refusal(context["root"], runner, revisions)


def _file_result(entry: dict, context: dict) -> dict:
    result = {
        **entry, "pinned_blob": context["blobs"].get(entry["path"]), "red": [], "red_on_load": [],
        "passed_on_base": [], "load_failure": None, "cases": [], "reason": None,
    }
    if entry["kind"] == EDITED:
        result["new_cases"] = []
        assess = assess_edited
    else:
        assess = assess_added
    reason = _reason_before_running(entry, context)
    if reason is not None:
        result["reason"] = reason
        return result
    result.update(assess(entry, context))
    for case in result["cases"]:
        if case["outcome"] == CASE_RED_ON_LOAD:
            result["red_on_load"].append({"classname": case["classname"], "name": case["name"]})
        else:
            result[case["outcome"]].append(case_name((case["classname"], case["name"])))
    return result


def _listed_files(base_replay: dict) -> list[dict]:
    return base_replay.get("files", []) + base_replay.get("edited", [])


def assessed_cases(base_replay: dict):
    for entry in _listed_files(base_replay):
        shared = {
            "path": entry["path"], "kind": entry["kind"], "runner": entry["runner"],
            "pinned_blob": entry.get("pinned_blob"),
        }
        if "cases" in entry:
            for case in entry["cases"]:
                yield {**shared, **case}
            continue
        for outcome in (CASE_RED, CASE_PASSED_ON_BASE):
            for display_name in entry.get(outcome, []):
                yield {**shared, "classname": "", "name": display_name, "outcome": outcome}


def load_only_cases(base_replay: dict) -> list[dict]:
    return [
        {"file": case["path"], "pinned_blob": case["pinned_blob"], "runner": case["runner"],
         "classname": case["classname"], "name": case["name"]}
        for case in assessed_cases(base_replay) if case["outcome"] == CASE_RED_ON_LOAD
    ]


def load_only_candidates(root: Path, base_replay: dict) -> list[dict]:
    failures = {
        entry["path"]: entry["load_failure"] for entry in _listed_files(base_replay) if entry.get("load_failure")
    }
    candidates = []
    for case in load_only_cases(base_replay):
        content = _git_bytes(root, "cat-file", "blob", case["pinned_blob"])
        encoding = "utf-8"
        if case["file"].endswith(".py"):
            try:
                encoding, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
            except SyntaxError:
                encoding = "utf-8"
        pinned_text = content.decode(encoding, errors="replace")
        candidates.append({**case, **failures[case["file"]], "pinned_text": pinned_text})
    return candidates


def delivered_blob(root: Path, path: str) -> str | None:
    return _tree_blobs(root, "HEAD", [path]).get(path)


def delivered_cases(
    root: Path, record: dict, path: str, runner_name: str, scratch_root: Path | None = None,
) -> tuple[set, str | None]:
    try:
        scratch = Path(scratch_root) if scratch_root is not None else Path(tempfile.gettempdir())
        unit_base = find_unit_base(root, record["base_sha"], record["unit_id"])
        runner = read_replay_config(root, record, unit_base)["runners"][runner_name]
        head = _git(root, "rev-parse", "HEAD").strip()
        refusal = link_refusal(root, runner, [("in the delivered tree", head), ("in the delivered tree", None)])
        if refusal is not None:
            return set(), refusal
        delivered = run_in_snapshot(root, head, {}, runner, path, record["unit_id"], scratch)
    except Exception as error:
        return set(), f"the delivered-tree run could not finish: {error}"
    if delivered.reason is not None:
        return set(), delivered.reason
    report = delivered.report
    errors = _base_errors(report, set())
    if errors:
        return set(), f"{CONTROL_NOT_GREEN}: in the delivered tree, {'; '.join(sorted(errors))}"
    if runner["report"] == PYTEST_DIALECT and delivered.exit_code not in (0, 1, PYTEST_NO_TESTS_EXIT_CODE):
        return set(), f"{REPORT_UNUSABLE}: pytest exited {delivered.exit_code} before completing"
    return set(report.outcomes), None


def _verdict(base_replay: dict) -> str:
    files = _listed_files(base_replay)
    if not files:
        return NO_TEST_CHANGES
    if any(entry["reason"] is not None for entry in files):
        return NOT_ASSESSED
    outcomes = {case["outcome"] for case in assessed_cases(base_replay)}
    if outcomes & FAILING_OUTCOMES:
        return RED
    if CASE_PASSED_ON_BASE in outcomes:
        return PASS_ON_BASE
    return NO_TEST_CHANGES


def _mixed(base_replay: dict) -> bool:
    outcomes = {case["outcome"] for case in assessed_cases(base_replay)}
    return bool(outcomes & FAILING_OUTCOMES) and CASE_PASSED_ON_BASE in outcomes


def _pinned_blobs(root: Path, pin: str | None, eligible: list[dict]) -> dict:
    if pin is None:
        return {}
    return _tree_blobs(root, pin, [entry["path"] for entry in eligible])


def _replay(root: Path, record: dict, scratch_root: Path, orphans: list[dict], config: dict | None) -> dict:
    unit_id = record["unit_id"]
    unit_base = find_unit_base(root, record["base_sha"], unit_id)
    pin, history = find_pin(root, unit_base, unit_id)
    if config is None:
        config = read_replay_config(root, record, unit_base)
    eligible = eligible_files(root, unit_base, config)
    blobs = _pinned_blobs(root, pin, eligible)
    test_data = pinned_test_data(root, unit_base, pin, config) if pin is not None else {}
    context = {
        "root": root,
        "unit_id": unit_id,
        "unit_base": unit_base,
        "pin": pin,
        "history": history,
        "config": config,
        "scratch_root": scratch_root,
        "blobs": blobs,
        "overlay": {path: _git_bytes(root, "cat-file", "blob", blob) for path, blob in blobs.items()},
        "test_data": {
            path: _git_bytes(root, "cat-file", "blob", pinned["blob"]) for path, pinned in test_data.items()
        },
        "test_data_modes": {path: pinned["mode"] for path, pinned in test_data.items()},
        "dependencies": dependency_changes(root, unit_base, pin) if pin is not None else [],
        "delivered_dependencies": delivered_dependency_changes(root, unit_base),
    }
    results = [_file_result(entry, context) for entry in eligible]
    listing = {
        "files": [entry for entry in results if entry["kind"] == ADDED],
        "edited": [entry for entry in results if entry["kind"] == EDITED],
    }
    return {
        "verdict": _verdict(listing),
        "unit_base": _short(unit_base),
        "pin": _short(pin),
        **listing,
        "mixed": _mixed(listing),
        "test_data": sorted(test_data),
        "pinned_changed": pinned_changes(root, pin, config, test_data) if pin is not None else [],
        "orphans": orphans,
    }


def not_run(reason: str) -> dict:
    return {"verdict": NOT_RUN, "reason": reason}


def _approved_spec_entries(root: Path, commit: str, unit_id: str) -> list[spec_rules.UnitEntry]:
    listing = _git(root, "ls-tree", "-r", "-z", "--name-only", commit, "--", *SPEC_DIRECTORIES)
    entries = []
    for path in _null_separated(listing):
        if str(PurePosixPath(path).parent) not in SPEC_DIRECTORIES or not path.endswith(".md"):
            continue
        text = _git(root, "show", f"{commit}:{path}")
        if parse_frontmatter(text).get("status") != "approved":
            continue
        build_plan = build_plan_section(text) or ""
        entries.extend(entry for entry in spec_rules.unit_entries(build_plan) if entry.unit_id == unit_id)
    return entries


def no_new_behavior_reason(root: Path, record: dict) -> str | None:
    try:
        unit_base = find_unit_base(root, record["base_sha"], record["unit_id"])
        entries = _approved_spec_entries(root, unit_base, record["unit_id"])
    except ReplayError:
        return None
    if len(entries) != 1:
        return None
    declarations = [
        match.group(1).strip()
        for line in entries[0].body.splitlines()
        if (match := NO_NEW_BEHAVIOR_LINE.match(line)) is not None
    ]
    if len(declarations) != 1 or not declarations[0]:
        return None
    return declarations[0]


def replay(root: Path, record: dict, scratch_root: Path | None = None, config: dict | None = None) -> dict:
    try:
        scratch = Path(scratch_root) if scratch_root is not None else Path(tempfile.gettempdir())
        orphans = find_orphans(root)
        return _replay(root, record, scratch, orphans, config)
    except ReplayError as error:
        return {"verdict": NOT_ASSESSED, "reason": f"the replay could not read git: {error}"}
    except Exception as error:
        return {"verdict": NOT_ASSESSED, "reason": f"the replay could not finish: {error}"}


BACKFILL_GATE_CONFIG = "studio/.studio/implementation_loop.toml"
BACKFILL_PATH = "studio/evals/red_on_base/backfill.json"
TRACKED_BACKFILL = Path(__file__).resolve().parent / "evals" / "red_on_base" / "backfill.json"

SQUASHED = "squashed"
INTERLEAVED = "interleaved"
SEVERAL_CHAINS = "several-chains"
MERGE_IN_CHAIN = "merge-in-chain"
NO_WRITER = "no-writer"

REPLAY_ALARM = "replay"
PIN_ALARM = "pin"
CHARACTERIZATION = "characterization"
FALSE_ALERTS = ("legitimate-test-fix", "tool-fault")
TRUE_ALERTS = ("vacuous-test", "weakened-test")
CLASSIFICATIONS = (*TRUE_ALERTS, CHARACTERIZATION, *FALSE_ALERTS)

UNIT_SUBJECT = re.compile(r"(writer|writer\(stuck\)|editor): ([A-Za-z0-9_]+)")
BODY_MENTION = re.compile(r"^\s*(?:[*-]\s+)?(?:writer|writer\(stuck\)|editor): ([A-Za-z0-9_]+)", re.MULTILINE)


@dataclass
class Commit:
    sha: str
    parents: list
    subject: str
    body: str


def read_history(root: Path, rev: str) -> list[Commit]:
    listing = _git(root, "log", "--format=%H%x00%P%x00%s%x00%b%x1e", rev)
    commits = []
    for entry in listing.split("\x1e"):
        entry = entry.strip("\n")
        if not entry:
            continue
        sha, parents, subject, body = entry.split("\0", 3)
        commits.append(Commit(sha, parents.split(), subject, body))
    return commits


def _is_writer(commit: Commit) -> bool:
    match = UNIT_SUBJECT.match(commit.subject)
    return match is not None and match.group(1) == "writer"


def _nearest_unit_commit(start: Commit, unit_shas: set, by_sha: dict) -> tuple[str | None, bool]:
    current = by_sha.get(start.parents[0])
    while current is not None and current.sha not in unit_shas and len(current.parents) == 1:
        current = by_sha.get(current.parents[0])
    if current is None:
        return None, False
    if current.sha in unit_shas:
        return current.sha, False
    waiting = list(current.parents)
    seen = set(waiting)
    while waiting:
        sha = waiting.pop()
        if sha in unit_shas:
            return sha, True
        parents = by_sha[sha].parents if sha in by_sha else []
        for parent in parents:
            if parent not in seen:
                seen.add(parent)
                waiting.append(parent)
    return None, True


def _split_chains(roots: list[Commit], unit_shas: set, by_sha: dict, linked_parents: set) -> str:
    unlinked = 0
    through_merge = False
    for root_commit in roots:
        found, merged = _nearest_unit_commit(root_commit, unit_shas, by_sha)
        if found is None:
            unlinked += 1
            continue
        if found in linked_parents:
            return SEVERAL_CHAINS
        linked_parents.add(found)
        through_merge = through_merge or merged
    if unlinked != 1:
        return SEVERAL_CHAINS
    if through_merge:
        return MERGE_IN_CHAIN
    return INTERLEAVED


def _classify_history(unit_commits: list[Commit], by_sha: dict) -> tuple[str | None, list[Commit]]:
    if any(len(commit.parents) != 1 for commit in unit_commits):
        return MERGE_IN_CHAIN, []
    unit_shas = {commit.sha for commit in unit_commits}
    children = {}
    roots = []
    for commit in unit_commits:
        parent = commit.parents[0]
        if parent not in unit_shas:
            roots.append(commit)
            continue
        if parent in children:
            return SEVERAL_CHAINS, []
        children[parent] = commit
    if len(roots) != 1:
        return _split_chains(roots, unit_shas, by_sha, set(children)), []
    chain = [roots[0]]
    while chain[-1].sha in children:
        chain.append(children[chain[-1].sha])
    if not any(_is_writer(commit) for commit in chain):
        return NO_WRITER, chain
    return None, chain


def find_units(commits: list[Commit]) -> tuple[list[dict], list[dict]]:
    by_sha = {commit.sha: commit for commit in commits}
    oldest_first = list(reversed(commits))
    members = {}
    for commit in oldest_first:
        match = UNIT_SUBJECT.match(commit.subject)
        if match is not None:
            members.setdefault(match.group(2), []).append(commit)
    chains = []
    ambiguous = []
    for unit_id, unit_commits in members.items():
        kind, chain = _classify_history(unit_commits, by_sha)
        if kind is not None:
            ambiguous.append({"unit_id": unit_id, "kind": kind, "commits": [commit.sha for commit in unit_commits]})
            continue
        chains.append({
            "unit_id": unit_id,
            "unit_base": chain[0].parents[0],
            "pin": next(commit.sha for commit in chain if _is_writer(commit)),
            "tip": chain[-1].sha,
        })
    mentions = {}
    for commit in oldest_first:
        for match in BODY_MENTION.finditer(commit.body):
            unit_id = match.group(1)
            if unit_id not in members and commit.sha not in mentions.get(unit_id, []):
                mentions.setdefault(unit_id, []).append(commit.sha)
    for unit_id, shas in mentions.items():
        ambiguous.append({"unit_id": unit_id, "kind": SQUASHED, "commits": shas})
    return chains, ambiguous


def backfill_config(root: Path, rev: str) -> dict:
    text = _git_bytes(root, "show", f"{rev}:{BACKFILL_GATE_CONFIG}").decode("utf-8")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ReplayError(f"{BACKFILL_GATE_CONFIG} at {_short(rev)} is not valid TOML ({error})") from error
    runners, test_files = parse_replay_tables(data)
    return {"runners": runners, "test_files": test_files, "changed": False, "gate_config": BACKFILL_GATE_CONFIG}


def replay_chain(root: Path, chain: dict, config: dict, scratch_root: Path) -> dict:
    parent = Path(tempfile.mkdtemp(prefix=_snapshot_name(chain["unit_id"]), dir=str(scratch_root))).resolve()
    tree = parent / "tree"
    tip = chain["tip"]
    added = False
    try:
        completed = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", "--quiet", str(tree), tip],
            cwd=str(root), capture_output=True, text=True,
        )
        if completed.returncode != 0:
            why = completed.stderr.strip()
            return {"verdict": NOT_ASSESSED, "reason": f"{SNAPSHOT_FAILED}: `git worktree add` at {_short(tip)}: {why}"}
        added = True
        result = replay(tree, {"unit_id": chain["unit_id"], "base_sha": tip}, scratch_root, config)
    finally:
        if added:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=str(root), capture_output=True)
        shutil.rmtree(parent, ignore_errors=True)
    return {key: value for key, value in result.items() if key not in ("unit_base", "pin", "orphans")}


def alarms_for(outcome: dict) -> list[dict]:
    alarms = []
    for case in assessed_cases(outcome):
        if case["outcome"] == CASE_PASSED_ON_BASE:
            display_name = case_name((case["classname"], case["name"]))
            alarms.append({"kind": REPLAY_ALARM, "path": case["path"], "case": display_name})
    for entry in outcome.get("pinned_changed", []):
        alarms.append({"kind": PIN_ALARM, "path": entry["path"], "case": entry["change"]})
    return alarms


def _alarm_identity(alarm: dict) -> tuple:
    return alarm["kind"], alarm["path"], alarm["case"]


def _unit_key(unit: dict) -> tuple:
    return unit["unit_id"], unit["unit_base"], unit["pin"], unit["tip"]


def carry_classifications(previous_units: list[dict], units: list[dict]) -> None:
    earlier = {_unit_key(unit): unit for unit in previous_units}
    for unit in units:
        match = earlier.get(_unit_key(unit))
        if match is None or match["outcome"] != unit["outcome"]:
            continue
        known = {_alarm_identity(alarm): alarm for alarm in match["alarms"]}
        for alarm in unit["alarms"]:
            old = known.get(_alarm_identity(alarm))
            if old is not None:
                alarm["classification"] = old.get("classification")
                alarm["note"] = old.get("note", "")


def would_hold(outcome: dict) -> bool:
    if outcome["verdict"] in (NOT_ASSESSED, PASS_ON_BASE) or outcome.get("pinned_changed"):
        return True
    return any(entry["new_cases"] or entry["reason"] for entry in outcome.get("edited", []))


def _reason_name(reason: str) -> str:
    return reason.split(":")[0]


def count_totals(units: list[dict], ambiguous: list[dict]) -> dict:
    files = [entry for unit in units for entry in unit["outcome"].get("files", []) + unit["outcome"].get("edited", [])]
    alarms = [alarm for unit in units for alarm in alarms_for(unit["outcome"])]
    cases = [case for unit in units for case in assessed_cases(unit["outcome"])]
    not_assessed = Counter(_reason_name(entry["reason"]) for entry in files if entry["reason"])
    return {
        "units_replayed": len(units),
        "eligible_files": len(files),
        "assessed_files": sum(1 for entry in files if entry["reason"] is None),
        "not_assessed": dict(sorted(not_assessed.items())),
        "units_not_replayed": sum(1 for unit in units if "files" not in unit["outcome"]),
        "ambiguous": dict(sorted(Counter(entry["kind"] for entry in ambiguous).items())),
        "replay_alarms": sum(1 for alarm in alarms if alarm["kind"] == REPLAY_ALARM),
        "pin_alarms": sum(1 for alarm in alarms if alarm["kind"] == PIN_ALARM),
        "units_that_would_hold": sum(1 for unit in units if would_hold(unit["outcome"])),
        "mixed_units": sum(1 for unit in units if unit["outcome"].get("mixed")),
        "red_on_load_cases": sum(1 for case in cases if case["outcome"] == CASE_RED_ON_LOAD),
    }


def _previous_units(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    units = data.get("units") if isinstance(data, dict) else None
    if isinstance(units, list):
        return units
    return []


def backfill(root: Path, rev: str, scratch_root: Path | None = None) -> Path:
    endpoint = _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    scratch = Path(scratch_root) if scratch_root is not None else Path(tempfile.gettempdir())
    config = backfill_config(root, endpoint)
    chains, ambiguous = find_units(read_history(root, endpoint))
    units = []
    for chain in chains:
        outcome = replay_chain(root, chain, config, scratch)
        print(f"{chain['unit_id']}: {outcome['verdict']}", file=sys.stderr, flush=True)
        alarms = [{**alarm, "classification": None, "note": ""} for alarm in alarms_for(outcome)]
        units.append({**chain, "outcome": outcome, "alarms": alarms})
    output = root / BACKFILL_PATH
    carry_classifications(_previous_units(output), units)
    document = {
        "rev": endpoint,
        "gate_config": BACKFILL_GATE_CONFIG,
        "units": units,
        "ambiguous": ambiguous,
        "totals": count_totals(units, ambiguous),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return output


def _share(count: int, denominator: int, noun: str) -> str:
    if denominator == 0:
        return f"no estimate (0 {noun})"
    return f"{count}/{denominator} {noun} ({100 * count / denominator:.0f}%)"


def _summary_problems(document: dict) -> list[str]:
    units = document.get("units")
    if not isinstance(units, list) or not units:
        return ["the backfill is empty: it holds no replayed unit"]
    problems = []
    for unit in units:
        listed = [_alarm_identity(alarm) for alarm in unit["alarms"]]
        derived = [_alarm_identity(alarm) for alarm in alarms_for(unit["outcome"])]
        if listed != derived:
            problems.append(f"unreconciled: {unit['unit_id']}'s alarms do not match its outcome")
        for alarm in unit["alarms"]:
            if alarm.get("classification") not in CLASSIFICATIONS:
                problems.append(f"unclassified: {unit['unit_id']} {alarm['kind']} alarm {alarm['path']} {alarm['case']}")
    recounted = count_totals(units, document.get("ambiguous", []))
    if document.get("totals") != recounted:
        problems.append(f"unreconciled: the recorded totals {document.get('totals')} do not match a recount {recounted}")
    return problems


def _counted_lines(heading: str, counts: dict) -> list[str]:
    lines = [f"{heading}: {sum(counts.values())}"]
    for name, count in counts.items():
        lines.append(f"  {name}: {count}")
    return lines


def summary_lines(document: dict) -> list[str]:
    units = document["units"]
    totals = document["totals"]
    alarms = [alarm for unit in units for alarm in unit["alarms"]]
    false_alerts = Counter(alarm["kind"] for alarm in alarms if alarm["classification"] in FALSE_ALERTS)
    characterizations = sum(1 for alarm in alarms if alarm["classification"] == CHARACTERIZATION)
    held = [unit for unit in units if would_hold(unit["outcome"])]
    needless = [unit for unit in held if not any(alarm["classification"] in TRUE_ALERTS for alarm in unit["alarms"])]
    added_units = [unit for unit in units if unit["outcome"].get("files")]
    added_files = sum(len(unit["outcome"]["files"]) for unit in added_units)
    edited_units = [unit for unit in units if any(entry["new_cases"] for entry in unit["outcome"].get("edited", []))]
    new_cases = sum(len(entry["new_cases"]) for unit in edited_units for entry in unit["outcome"]["edited"])
    return [
        f"backfill to {_short(document['rev'])}",
        f"units replayed: {totals['units_replayed']}",
        *_counted_lines("histories not replayed", totals["ambiguous"]),
        f"eligible test files: {totals['eligible_files']}",
        f"assessed: {totals['assessed_files']}",
        *_counted_lines("not assessed", totals["not_assessed"]),
        f"units the replay could not run: {totals['units_not_replayed']}",
        f"replay alerts: {totals['replay_alarms']}, of them false alerts: {false_alerts[REPLAY_ALARM]}",
        f"pin alerts: {totals['pin_alarms']}, of them false alerts: {false_alerts[PIN_ALARM]}",
        f"characterization, counted apart from false alerts: {characterizations}",
        f"units that would hold, with choice (a) for both open rules: {len(held)}",
        f"false-alert share: {_share(false_alerts.total(), len(alarms), 'alerts')}",
        f"needless-hold share: {_share(len(needless), len(held), 'held units')}",
        f"population, added test files: {len(added_units)} units, {added_files} files",
        f"population, new cases in edited test files: {len(edited_units)} units, {new_cases} cases",
        f"mixed units: {totals['mixed_units']}",
        f"cases that only failed to load on base: {totals['red_on_load_cases']}",
    ]


def summarize(path: Path) -> tuple[int, str]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        return 1, f"{path}: the backfill is empty: it cannot be read ({error})"
    except ValueError as error:
        return 1, f"{path}: the backfill is empty: it is not JSON ({error})"
    if not isinstance(document, dict):
        return 1, f"{path}: the backfill is empty: it holds no replayed unit"
    problems = _summary_problems(document)
    if problems:
        return 1, "\n".join(f"{path}: {problem}" for problem in problems)
    return 0, "\n".join(summary_lines(document))


def default_gate_config(root: Path) -> Path:
    package = root / "studio"
    if (package / "impl_loop.py").is_file():
        return package / ".studio" / "implementation_loop.toml"
    return root / ".studio" / "implementation_loop.toml"


def _tried_case_lines(report: Report) -> list[str]:
    lines = []
    for identity in sorted(report.outcomes, key=case_name):
        phase = report.phases[identity]
        line = f"{case_name(identity)}: {report.outcomes[identity]}"
        if phase is not None:
            line += f" ({phase})"
        lines.append(line)
    lines.extend(f"suite error: {error}" for error in sorted(report.suite_errors))
    lines.extend(f"reported twice: {name}" for name in sorted(set(report.duplicates)))
    return lines


def try_runner(root: Path, gate_config: Path, table_name: str, path: str) -> tuple[int, str]:
    table = f"[gate.replay.{table_name}]"
    try:
        with open(gate_config, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        return 1, f"{NO_RUNNER}: {gate_config} could not be read ({error})"
    runners, test_files = parse_replay_tables(data)
    runner = runners.get(table_name)
    if runner is None:
        return 1, f"{NO_RUNNER}: {gate_config} holds no {table} table with a files list"
    if runner["unusable"] is not None:
        return 1, f"{NO_RUNNER}: {table} is not usable: {runner['unusable']}"
    recognized = recognize(path, {"runners": runners, "test_files": test_files})
    if recognized is None or recognized["runner"] is None:
        return 1, f"{NO_RUNNER}: no files pattern of {table} matches {path}"
    if recognized["runner"] != table_name:
        return 1, f"{NO_RUNNER}: [{recognized['matched_by']}] comes first and matches {path}, so {table} never runs it"
    try:
        scratch = Path(tempfile.gettempdir())
        head = _git(root, "rev-parse", "HEAD").strip()
        if path not in _tree_blobs(root, head, [path]):
            return 1, f"{SNAPSHOT_FAILED}: {path} is not in the commit at HEAD {_short(head)}; commit it first"
        refusal = link_refusal(root, runner, [(f"at HEAD {_short(head)}", head), ("in the index", None)])
        if refusal is not None:
            return 1, refusal
        result = run_in_snapshot(root, head, {}, runner, path, "try", scratch)
    except ReplayError as error:
        return 1, f"{SNAPSHOT_FAILED}: {error}"
    if result.reason is not None:
        return 1, result.reason
    heading = f"{table} ran {path} at {_short(head)} and exited {result.exit_code}"
    case_lines = _tried_case_lines(result.report)
    if not case_lines:
        case_lines = ["the report holds no case"]
    return 0, "\n".join([heading, *case_lines])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="red_on_base.py")
    commands = parser.add_subparsers(dest="command", required=True)
    backfill_parser = commands.add_parser("backfill", help=f"replay every unit in history and write {BACKFILL_PATH}")
    backfill_parser.add_argument("--rev", required=True, help="the fixed commit the history is read up to")
    summary_parser = commands.add_parser("summary", help="check the backfill is classified and print its counts")
    summary_parser.add_argument("file", nargs="?", default=str(TRACKED_BACKFILL))
    try_parser = commands.add_parser("try", help="run one test file through a replay table at HEAD and print its cases")
    try_parser.add_argument("table", help="the name in [gate.replay.<name>]")
    try_parser.add_argument("file", help="the test file, relative to the repository root")
    try_parser.add_argument("--config", help="the gate config; default: the repository's implementation_loop.toml")
    arguments = parser.parse_args(argv)
    if arguments.command == "try":
        try:
            root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        except ReplayError as error:
            print(error, file=sys.stderr)
            return 2
        gate_config = Path(arguments.config) if arguments.config else default_gate_config(root)
        code, text = try_runner(root, gate_config, arguments.table, arguments.file)
        print(text, file=sys.stdout if code == 0 else sys.stderr)
        return code
    if arguments.command == "backfill":
        try:
            root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
            output = backfill(root, arguments.rev)
        except ReplayError as error:
            print(error, file=sys.stderr)
            return 2
        print(f"wrote {output}")
        return 0
    code, text = summarize(Path(arguments.file))
    if code == 0:
        print(text)
    else:
        print(text, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
