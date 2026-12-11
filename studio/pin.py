from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PIN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
PIN_FILE = Path(".studio") / "VERSION"
SOURCE_CHECKOUT = "source-checkout"
UNVERIFIED_EXIT = 4
REFUSED_EXIT = 2
DEFAULT_REMOTE = "https://github.com/eladrianovalle/TheStudio.git"
STUDIO_CONVENTION = (
    "Studio's instructions write every Studio command as `motora <arguments>`. Run it as written when "
    "`motora` is on your PATH. Otherwise run "
    '`python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher/studio/plugin/claude/bin/motora" <arguments>`. '
    "If that file is missing, first run "
    '`git clone --depth 1 ' + DEFAULT_REMOTE + ' "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher"`.'
)
AGENTS_LINE = (
    "Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/motora:spec`, "
    "`/motora:forge`, `/motora:run-phase` and `/motora:run-studio-phase`, run `motora prompt <name>` "
    "and follow what it prints. " + STUDIO_CONVENTION
)
OLD_HANDLER_MARKER = ".studio/source/"
OLD_HANDLER_CONTEXT = (
    "An old Studio hook is still registered in .claude/settings.local.json. "
    "Tell the user: run `motora migrate` to retire it."
)


def _git(directory: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        environment.pop(name, None)
    return subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, text=True, env=environment)


def _read_json_object(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_through_rename(path: Path, content: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        if os.path.lexists(path):
            shutil.copymode(path, temporary)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        if os.path.lexists(temporary):
            os.unlink(temporary)
        raise


def write_pin(project_root: Path, tag: str) -> None:
    write_through_rename(Path(project_root) / PIN_FILE, (tag + "\n").encode("utf-8"))


def tag_pin(project_root: Path) -> str | None:
    try:
        lines = (Path(project_root) / PIN_FILE).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    if len(lines) != 1 or not PIN_PATTERN.fullmatch(lines[0]):
        return None
    return lines[0]


def registers_old_handler(project_root: Path) -> bool:
    if tag_pin(project_root) is None:
        return False
    settings = _read_json_object(Path(project_root) / ".claude" / "settings.local.json")
    hooks = settings.get("hooks") if settings is not None else None
    if not isinstance(hooks, dict):
        return False
    for groups in hooks.values():
        for group in groups if isinstance(groups, list) else []:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            for handler in handlers if isinstance(handlers, list) else []:
                if isinstance(handler, dict) and OLD_HANDLER_MARKER in str(handler.get("command", "")):
                    return True
    return False


def engine_marker(engine_dir: Path) -> dict | None:
    marker = _read_json_object(Path(engine_dir).parent / ".git" / "studio-engine.json")
    if marker is None or not isinstance(marker.get("tag"), str):
        return None
    return marker


def resolve_tag(command: str, requested_tag: str | None, engine_dir: Path) -> str:
    marker = engine_marker(engine_dir)
    tag = requested_tag or (marker["tag"] if marker is not None else None)
    if tag is None or not PIN_PATTERN.fullmatch(tag):
        raise ValueError(f"{command} needs --to <tag> naming one release tag when it does not run from a pinned engine")
    return tag


def engine_identity(engine_dir: Path) -> str:
    marker = engine_marker(engine_dir)
    return marker["tag"] if marker is not None else SOURCE_CHECKOUT


def pinned_identity(work_dir: Path) -> str:
    return tag_pin(work_dir) or SOURCE_CHECKOUT


def is_source_checkout(top_level: Path) -> bool:
    package = Path(top_level) / "studio"
    manifest = _read_json_object(package / "studio.manifest.json")
    return manifest is not None and "engine_api" in manifest and (package / "run_phase.py").is_file()


def pin_eligibility(project_root: Path) -> str | None:
    if _git(project_root, "check-ignore", "--quiet", "--", PIN_FILE.as_posix()).returncode == 0:
        return "pin_ignored"
    return None


def _cache_entry_problems(checkout: Path, commit: str | None) -> list[str]:
    problems = []
    status = _git(checkout, "--no-optional-locks", "status", "--porcelain")
    if status.returncode != 0:
        problems.append(f"git status failed in {checkout}; delete it")
    elif status.stdout.strip():
        problems.append(f"the cache entry has changed files; delete {checkout}")
    head = _git(checkout, "rev-parse", "HEAD")
    if head.returncode != 0 or head.stdout.strip() != commit:
        problems.append(f"the cache entry's HEAD is not the commit its marker records; delete {checkout}")
    return problems


def where(engine_dir: Path, project_root: Path | None, output_root: Path) -> tuple[dict, int]:
    marker = engine_marker(engine_dir)
    report = {
        "schema": 1, "source": SOURCE_CHECKOUT, "tag": None, "commit": None,
        "engine_dir": str(engine_dir), "python": sys.executable,
        "project_root": str(project_root) if project_root is not None else None,
        "output_root": str(output_root), "verified": None, "problems": [],
    }
    if marker is None:
        head = _git(engine_dir, "rev-parse", "HEAD")
        report["commit"] = head.stdout.strip() if head.returncode == 0 else None
        return report, 0
    problems = _cache_entry_problems(Path(engine_dir).parent, marker.get("commit"))
    report.update(source="pin", tag=marker["tag"], commit=marker.get("commit"),
                  verified=not problems, problems=problems)
    return report, UNVERIFIED_EXIT if problems else 0


def _refused(reason: str) -> tuple[dict, int]:
    return {"schema": 1, "status": "refused", "refused_because": reason}, REFUSED_EXIT


def _write_agents_line(project: Path) -> None:
    agents = project / "AGENTS.md"
    content = agents.read_text(encoding="utf-8") if agents.exists() else ""
    if AGENTS_LINE in content.splitlines():
        return
    separator = ""
    if content:
        separator = "\n" if content.endswith("\n") else "\n\n"
    with agents.open("a", encoding="utf-8") as handle:
        handle.write(separator + AGENTS_LINE + "\n")


def init(engine_dir: Path, start: Path, requested_tag: str | None) -> tuple[dict, int]:
    top_level = _git(start, "rev-parse", "--show-toplevel")
    if top_level.returncode != 0:
        return _refused("not_a_git_repository")
    project = Path(top_level.stdout.strip())
    if (project / PIN_FILE).exists():
        return _refused("already_pinned")
    if is_source_checkout(project):
        return _refused("source_checkout")
    ineligible = pin_eligibility(project)
    if ineligible is not None:
        return _refused(ineligible)
    tag = resolve_tag("init", requested_tag, engine_dir)
    (project / ".studio" / "output").mkdir(parents=True, exist_ok=True)
    _write_agents_line(project)
    write_pin(project, tag)
    return {"schema": 1, "status": "pinned", "pin": tag, "project_root": str(project)}, 0
