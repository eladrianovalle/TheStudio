import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from datetime import date
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
LIVE_PROOFS = REPO / "specs" / "pinned-engine-live-proofs.json"
LAUNCHER = REPO / "studio" / "plugin" / "claude" / "bin" / "motora"
MARKER = Path(".git") / "studio-engine.json"

SECTION_CHECKS = {
    "u1": (
        "engine_commit_is_peeled_tag", "writer_ran_engine", "writer_saw_override", "gate_saw_override",
        "checker_passed", "control_probe_reached_network", "writer_probe_denied",
        "attempt_record_in_worktree", "engine_checkout_unchanged",
    ),
    "u2": (
        "each_pin_gets_its_own_body", "literal_arguments", "correct_refuses_model_invocation",
        "finding_verifier_listed",
    ),
    "u3": (
        "matcher_blocks_git_with_launcher_unavailable", "matcher_skips_unrelated_bash_with_launcher_unavailable",
        "policy_denial_through_registration", "observation_in_trusted_clone", "no_observation_with_plugin_disabled",
        "hook_runs_in_entered_worktree", "forge_writer_runs_no_studio_hook",
    ),
}
COMMAND_FORMS = ("bang-line", "fallback")

_COMMIT = re.compile(r"[0-9a-f]{40}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MACHINE_PATH = re.compile(r"(?:^|[\s\"'=:(,\[])(?:/|\\\\|~|\$(?:HOME|\{HOME\})|[A-Za-z]:[\\/])")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _iso_date(value) -> bool:
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _commit(value) -> bool:
    return isinstance(value, str) and _COMMIT.fullmatch(value) is not None


def section_problems(name: str, section) -> list[str]:
    if not isinstance(section, dict):
        return [f"{name} is not an object"]
    problems = []
    if not _commit(section.get("candidate_commit")):
        problems.append(f"{name}.candidate_commit is not a 40-hex commit")
    if not _iso_date(section.get("recorded_on")):
        problems.append(f"{name}.recorded_on is not an ISO date")
    version = section.get("claude_code_version")
    if not isinstance(version, str) or not version.strip():
        problems.append(f"{name}.claude_code_version is missing")
    if name == "u1":
        if not _commit(section.get("engine_commit")):
            problems.append("u1.engine_commit is not a 40-hex commit")
        record = section.get("attempt_record")
        if not isinstance(record, str) or not record.startswith(".studio/output/impl_loop/"):
            problems.append("u1.attempt_record is not under .studio/output/impl_loop/")
    if name == "u2" and section.get("command_form") not in COMMAND_FORMS:
        problems.append("u2.command_form is neither bang-line nor fallback")
    checks = section.get("checks")
    if not isinstance(checks, dict):
        return problems + [f"{name}.checks is not an object"]
    for check in SECTION_CHECKS[name]:
        if check not in checks:
            problems.append(f"{name}.checks.{check} is missing")
    for check, result in checks.items():
        if result is not True:
            problems.append(f"{name}.checks.{check} is not true")
    return problems


def live_proof_problems(document) -> list[str]:
    if not isinstance(document, dict):
        return ["the record is not an object"]
    problems = []
    schema = document.get("schema")
    if type(schema) is not int or schema != 1:
        problems.append("schema is not 1")
    for name, section in document.items():
        if name == "schema":
            continue
        if name not in SECTION_CHECKS:
            problems.append(f"unknown section {name}")
            continue
        problems.extend(section_problems(name, section))
    for text in _strings(document):
        if _MACHINE_PATH.search(text):
            problems.append(f"absolute or home-relative path in {text!r}")
    return problems


def clean_env(**extra: str) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.startswith("STUDIO_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(extra)
    return env


def tree_digests(root: Path) -> dict[str, str]:
    digests = {}
    for directory, _subdirectories, files in os.walk(root):
        for name in files:
            path = Path(directory) / name
            digests[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def set_writable(root: Path, writable: bool) -> None:
    write_bits = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
    paths = []
    for directory, _subdirectories, files in os.walk(root):
        paths.append(Path(directory))
        paths.extend(Path(directory) / name for name in files)
    for path in paths:
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            continue
        path.chmod(mode | stat.S_IWUSR if writable else mode & ~write_bits)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def engine_files() -> list[str]:
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "studio"],
        check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    return [name for name in listed if name and not name.startswith("studio/tests/") and (REPO / name).is_file()]


def copy_engine(checkout: Path) -> Path:
    for name in engine_files():
        target = checkout / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, target)
    return checkout / "studio"


def copy_engine_with_results(checkout: Path, results: dict) -> Path:
    studio = copy_engine(checkout)
    (studio / "evals" / "forge_editor" / "results.json").write_text(json.dumps(results), encoding="utf-8")
    return studio


def write_marker(checkout: Path, tag: str, commit: str = "0" * 40) -> None:
    marker = checkout / MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"tag": tag, "commit": commit, "remote": "fixture", "engine_api": 1}),
                      encoding="utf-8")


def init_repository(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    git(root, "config", "maintenance.auto", "false")
