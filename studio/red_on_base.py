from __future__ import annotations

import fnmatch
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

import gate_routes

RUN_TIMEOUT_SECONDS = 600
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

ADDED = "added"
EDITED = "edited"

DEFAULT_TEST_NAMES = (
    "test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*_test.go",
    "*Test.cs", "*Tests.cs", "*Test.java", "*Tests.java", "*Test.kt",
)

DEPENDENCY_FILES = (
    "pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "Pipfile", "Pipfile.lock",
    "poetry.lock", "uv.lock", "package.json", "package-lock.json", "npm-shrinkwrap.json",
    "yarn.lock", "pnpm-lock.yaml",
)

SUPPORTED_RUNNERS = ("pytest", "node")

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


@dataclass
class RunResult:
    report: Report | None = None
    reason: str | None = None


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


def find_unit_base(root: Path, base_sha: str, unit_id: str) -> str:
    current = _git(root, "rev-parse", "--verify", f"{base_sha}^{{commit}}").strip()
    while True:
        parents, _, subject = _git(root, "log", "-1", "--format=%P%x00%s", current).rstrip("\n").partition("\0")
        if not _is_unit_commit(subject, unit_id) or not parents.split():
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
        if not _is_unit_commit(subject, unit_id):
            return None, f"{HISTORY_AMBIGUOUS}: {_short(sha)} `{subject}` is not one of this unit's commits"
    if commits[-1][1].split()[0] != unit_base:
        return None, f"{HISTORY_AMBIGUOUS}: the chain to HEAD does not start at the unit base {_short(unit_base)}"
    writers = [sha for sha, _, subject in commits if _is_pin_candidate(subject, unit_id)]
    if not writers:
        return None, f"{HISTORY_AMBIGUOUS}: the chain holds no `writer: {unit_id}` commit"
    return writers[-1], None


def _valid_text_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(entry, str) and entry for entry in value)


def _valid_runner(table: object) -> bool:
    if not isinstance(table, dict):
        return False
    if not _valid_text_list(table.get("files")) or not _valid_text_list(table.get("argv")):
        return False
    cwd = table.get("cwd", "")
    if not isinstance(cwd, str):
        return False
    return not (cwd.startswith("/") or ".." in PurePosixPath(cwd).parts)


def read_replay_config(root: Path, record: dict, unit_base: str) -> dict:
    gate_config = record.get("gate_config")
    if gate_config is None:
        return {"runners": {}, "test_files": [], "changed": False, "gate_config": None}
    try:
        with open(root / gate_config, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    gate = data.get("gate", {})
    replay_table = gate.get("replay", {}) if isinstance(gate, dict) else {}
    if not isinstance(replay_table, dict):
        replay_table = {}
    runners = {
        name: {"files": replay_table[name]["files"], "argv": replay_table[name]["argv"],
               "cwd": replay_table[name].get("cwd", "")}
        for name in SUPPORTED_RUNNERS
        if _valid_runner(replay_table.get(name))
    }
    test_files = replay_table.get("test_files", [])
    if not _valid_text_list(test_files):
        test_files = []
    try:
        changed = gate_routes.config_changed(root, unit_base, gate_config, record.get("gate_config_sha256"))
    except gate_routes.RoutesError as error:
        raise ReplayError(str(error)) from error
    return {"runners": runners, "test_files": test_files, "changed": changed, "gate_config": gate_config}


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
    if needed in SUPPORTED_RUNNERS:
        return (
            f"{NO_RUNNER}: matches {pattern}; needs a {needed} runner, which Studio supports: "
            f"add a [gate.replay.{needed}] table whose files cover it"
        )
    if needed is None:
        return f"{NO_RUNNER}: matches {pattern}; needs a runner for its file type, which Studio does not support yet"
    return f"{NO_RUNNER}: matches {pattern}; needs a {needed} runner, which Studio does not support yet"


def _null_separated(text: str) -> list[str]:
    return [entry for entry in text.split("\0") if entry]


def _changed_paths(root: Path, commit: str) -> list[str]:
    candidates = set(_null_separated(
        _git(root, "diff", "--name-only", "--no-renames", "--diff-filter=AMT", "-z", commit, "--")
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


def pinned_changes(root: Path, unit_base: str, pin: str, config: dict) -> list[dict]:
    changes = [
        {"path": path, "change": "changed"}
        for path in _changed_paths(root, pin) if recognize(path, config) is not None
    ]
    added_by_pin = _null_separated(
        _git(root, "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z", unit_base, pin, "--")
    )
    for path in added_by_pin:
        if recognize(path, config) is not None and not os.path.lexists(root / path):
            changes.append({"path": path, "change": "gone"})
    return changes


def dependency_changes(root: Path, unit_base: str, pin: str) -> list[str]:
    changed = _null_separated(_git(root, "diff", "--name-only", "--no-renames", "-z", unit_base, pin, "--"))
    return [
        path for path in changed
        if any(fnmatch.fnmatchcase(PurePosixPath(path).name, pattern) for pattern in DEPENDENCY_FILES)
    ]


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


def _report_flags(runner_name: str, report: Path) -> list[str]:
    if runner_name == "pytest":
        return ["-p", "no:cacheprovider", f"--junitxml={report}"]
    return [
        "--test", "--test-reporter=junit", f"--test-reporter-destination={report}",
        "--test-reporter=tap", f"--test-reporter-destination={report.with_suffix('.tap')}",
    ]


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


def _node_outcome(case: ElementTree.Element) -> tuple[str, str | None]:
    failure = case.find("failure")
    if failure is not None:
        failure_type = failure.get("type", "")
        if failure_type == "testCodeFailure":
            if NODE_FILE_PROCESS_FAILURE.search(failure.text or ""):
                return ERRORED, "load"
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


def _node_suite_errors(tap_path: Path) -> list[str]:
    lines = tap_path.read_text(encoding="utf-8", errors="replace").splitlines()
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


def read_report(report_path: Path, runner_name: str) -> RunResult:
    if not report_path.is_file():
        return RunResult(reason=f"{REPORT_UNUSABLE}: the runner wrote no report")
    try:
        document = ElementTree.parse(report_path)
    except ElementTree.ParseError as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report is not readable XML ({error})")
    except OSError as error:
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report could not be read ({error})")
    if document.getroot().tag not in ("testsuite", "testsuites"):
        return RunResult(reason=f"{REPORT_UNUSABLE}: the report is not JUnit XML")
    classify = _pytest_outcome if runner_name == "pytest" else _node_outcome
    report = Report()
    for case in document.getroot().iter("testcase"):
        identity = (case.get("classname", ""), case.get("name", ""))
        if identity in report.outcomes:
            report.duplicates.append(case_name(identity))
        report.outcomes[identity], report.phases[identity] = classify(case)
    if runner_name == "node":
        tap_path = report_path.with_suffix(".tap")
        if not tap_path.is_file():
            return RunResult(reason=f"{REPORT_UNUSABLE}: the runner wrote no TAP report")
        report.suite_errors = _node_suite_errors(tap_path)
    return RunResult(report=report)


def _execute(tree: Path, scratch: Path, runner_name: str, runner: dict, path: str) -> RunResult:
    report_path = scratch / "report.xml"
    working_directory = tree / runner["cwd"]
    test_file = tree / path
    if not working_directory.resolve().is_relative_to(tree) or not test_file.resolve().is_relative_to(tree):
        return RunResult(reason=f"{SNAPSHOT_FAILED}: the runner's directory or test file resolves outside the snapshot")
    target = os.path.relpath(test_file, working_directory)
    argv = [*runner["argv"], *_report_flags(runner_name, report_path), target]
    with open(scratch / "output.log", "wb") as output:
        try:
            process = subprocess.Popen(
                argv, cwd=str(working_directory), env=_run_environment(scratch), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
            )
        except OSError as error:
            return RunResult(reason=f"{REPORT_UNUSABLE}: `{shlex.join(argv)}` could not start ({error})")
        try:
            returncode = process.wait(timeout=RUN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            return RunResult(reason=f"{REPORT_UNUSABLE}: timed out after {RUN_TIMEOUT_SECONDS} seconds")
    if returncode < 0:
        return RunResult(reason=f"{REPORT_UNUSABLE}: killed by signal {-returncode}")
    return read_report(report_path, runner_name)


def _snapshot_name(unit_id: str) -> str:
    return f"{SNAPSHOT_PREFIX}{os.getpid()}-{re.sub(r'[^A-Za-z0-9_]', '_', unit_id)}-"


def run_in_snapshot(
    root: Path, commit: str, overlay: dict, runner_name: str, runner: dict, path: str,
    unit_id: str, scratch_root: Path,
) -> RunResult:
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
                destination = tree / overlay_path
                if destination.resolve() != destination:
                    return RunResult(reason=f"{SNAPSHOT_FAILED}: {overlay_path} crosses a symbolic link on base")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(content)
        except OSError as error:
            return RunResult(reason=f"{SNAPSHOT_FAILED}: could not write the pin's test files ({error})")
        scratch.mkdir()
        return _execute(tree, scratch, runner_name, runner, path)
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


def assess_added(entry: dict, context: dict) -> dict:
    root, runner_name, runner = context["root"], entry["runner"], context["config"]["runners"][entry["runner"]]
    control = run_in_snapshot(
        root, context["pin"], {}, runner_name, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    proof, reason = _control_reason(control)
    if reason is not None:
        return {"reason": reason}
    base = run_in_snapshot(
        root, context["unit_base"], context["overlay"], runner_name, runner, entry["path"],
        context["unit_id"], context["scratch_root"],
    )
    if base.reason is not None:
        return {"reason": base.reason}
    report = base.report
    if report.duplicates:
        return {"reason": f"{DUPLICATE_IDENTITY}: on base, {', '.join(sorted(set(report.duplicates)))}"}
    errors = _base_errors(report, proof)
    if errors:
        return {"reason": f"{BASE_ERROR}: {'; '.join(sorted(errors))}"}
    absent = proof - set(report.outcomes)
    if absent:
        return {"reason": f"{ABSENT_ON_BASE}: {', '.join(_names(absent))}"}
    return {
        "red": _names(identity for identity in proof if report.outcomes[identity] == FAILED),
        "passed_on_base": _names(identity for identity in proof if report.outcomes[identity] == PASSED),
    }


def assess_edited(entry: dict, context: dict) -> dict:
    root, runner_name, runner = context["root"], entry["runner"], context["config"]["runners"][entry["runner"]]
    before = run_in_snapshot(
        root, context["unit_base"], {}, runner_name, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    if before.reason is not None:
        return {"reason": before.reason}
    control = run_in_snapshot(
        root, context["pin"], {}, runner_name, runner, entry["path"], context["unit_id"], context["scratch_root"],
    )
    if control.reason is not None:
        return {"reason": control.reason}
    for label, result in (("on base", before), ("at the pin", control)):
        if result.report.duplicates:
            return {"reason": f"{DUPLICATE_IDENTITY}: {label}, {', '.join(sorted(set(result.report.duplicates)))}"}
    return {"new_cases": _names(set(control.report.outcomes) - set(before.report.outcomes))}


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
    if context["dependencies"]:
        return f"{DEPENDENCIES_CHANGED}: {', '.join(context['dependencies'])} changed between the unit base and the pin"
    return None


def _file_result(entry: dict, context: dict) -> dict:
    result = {
        "path": entry["path"],
        "kind": entry["kind"],
        "pattern": entry["pattern"],
        "matched_by": entry["matched_by"],
        "runner": entry["runner"],
    }
    if entry["kind"] == ADDED:
        result.update({"red": [], "passed_on_base": [], "reason": None})
        assess = assess_added
    else:
        result.update({"new_cases": [], "reason": None})
        assess = assess_edited
    reason = _reason_before_running(entry, context)
    if reason is not None:
        result["reason"] = reason
        return result
    result.update(assess(entry, context))
    return result


def _verdict(files: list[dict]) -> str:
    if not files:
        return NO_TEST_CHANGES
    if any(entry["reason"] is not None for entry in files):
        return NOT_ASSESSED
    if any(entry["red"] for entry in files):
        return RED
    return PASS_ON_BASE


def _overlay(root: Path, pin: str | None, eligible: list[dict]) -> dict:
    if pin is None:
        return {}
    pinned = _tree_blobs(root, pin, [entry["path"] for entry in eligible])
    return {path: _git_bytes(root, "cat-file", "blob", blob) for path, blob in pinned.items()}


def _replay(root: Path, record: dict, scratch_root: Path, orphans: list[dict]) -> dict:
    unit_id = record["unit_id"]
    unit_base = find_unit_base(root, record["base_sha"], unit_id)
    pin, history = find_pin(root, unit_base, unit_id)
    config = read_replay_config(root, record, unit_base)
    eligible = eligible_files(root, unit_base, config)
    context = {
        "root": root,
        "unit_id": unit_id,
        "unit_base": unit_base,
        "pin": pin,
        "history": history,
        "config": config,
        "scratch_root": scratch_root,
        "overlay": _overlay(root, pin, eligible),
        "dependencies": dependency_changes(root, unit_base, pin) if pin is not None else [],
    }
    results = [_file_result(entry, context) for entry in eligible]
    files = [entry for entry in results if entry["kind"] == ADDED]
    return {
        "verdict": _verdict(files),
        "unit_base": _short(unit_base),
        "pin": _short(pin),
        "files": files,
        "edited": [entry for entry in results if entry["kind"] == EDITED],
        "mixed": any(entry["red"] for entry in files) and any(entry["passed_on_base"] for entry in files),
        "pinned_changed": pinned_changes(root, unit_base, pin, config) if pin is not None else [],
        "orphans": orphans,
    }


def not_run(reason: str) -> dict:
    return {"verdict": NOT_RUN, "reason": reason}


def replay(root: Path, record: dict, scratch_root: Path | None = None) -> dict:
    try:
        scratch = Path(scratch_root) if scratch_root is not None else Path(tempfile.gettempdir())
        orphans = find_orphans(root)
        return _replay(root, record, scratch, orphans)
    except ReplayError as error:
        return {"verdict": NOT_ASSESSED, "reason": f"the replay could not read git: {error}"}
    except Exception as error:
        return {"verdict": NOT_ASSESSED, "reason": f"the replay could not finish: {error}"}
