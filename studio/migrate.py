from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

import pin
import served_prompts

DELETION_ROOTS = (".claude/commands", ".claude/workflows", ".studio/source")
ENTRY_POINT_ROOTS = (".claude/commands/", ".claude/workflows/")
SOURCE_ROOT = ".studio/source"
MANIFEST_FILE = Path(".studio") / "MANIFEST.json"
SETTINGS_FILE = Path(".claude") / "settings.local.json"
OBSERVATION_FILE = "studio-guard-observed"
OBSERVATION_WAIT = "plugin_guard_observation"
ENTRY_POINT_WAIT = "customized_entry_point:"
PLANNED_EXIT = 0
REFUSED_EXIT = 2
DIGEST_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
LEGACY_AGENTS_LINE = (
    "Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/spec`, `/forge`, "
    "`/run-phase` and `/run-studio-phase`, follow the matching file in `.claude/commands/` and use "
    "`.studio/source/run_phase.py`. Those files are a local Studio install: if they are missing, "
    "Studio is not set up in this checkout."
)
STUDIO_HANDLER_MARKERS = (
    ".studio/source/", "check-updates", "finish_check.py", "board/capture.mjs", "command_guard.py",
    "Studio guard",
)

_SHELL_WORD = r"(?:[A-Za-z0-9_@%+=:,./-]+|'(?:[^']|'\"'\"')*')"
_GUARD_SCRIPT = (
    r"(?:[A-Za-z0-9_@%+=:,./-]*/\.studio/source/command_guard\.py"
    r"|'(?:[^']|'\"'\"')*/\.studio/source/command_guard\.py')"
)
_COMMAND_PARTS = {
    "<double-quoted>": r'[^"]+',
    "<interpreter>": f"(?P<interpreter>{_SHELL_WORD})",
    "<guard-script>": f"(?P<script>{_GUARD_SCRIPT})",
    "<same-interpreter>": r"(?P=interpreter)",
    "<same-guard-script>": r"(?P=script)",
    "<quoted-text>": r"(?:[^']|'\"'\"')+?",
}
_RUN_PHASE = '"$CLAUDE_PROJECT_DIR/.studio/source/run_phase.py"'
_FINISH_CHECK = '"$CLAUDE_PROJECT_DIR/.studio/source/finish_check.py"'
_BOARD_CONFIG = '"$CLAUDE_PROJECT_DIR/.studio/board.json"'
_BOARD_CAPTURE = '"$CLAUDE_PROJECT_DIR/.studio/source/board/capture.mjs"'
_GUARD_WAYS_OUT = (
    "To repair it, re-run Studio's update: /studio-update, or <quoted-text> <quoted-text> update "
    "--target <quoted-text>. To remove the guard instead, the user deletes the command guard entries "
    "naming command_guard.py from <quoted-text>."
)
_GUARD_MISSING = (
    "Studio guard (missing): <quoted-text> is missing, so this command was stopped instead of going "
    "through unchecked. " + _GUARD_WAYS_OUT
)
_GUARD_FAILED = (
    "Studio guard (failed): the guard itself failed, with its error above, so this command was stopped "
    "instead of going through unchecked. " + _GUARD_WAYS_OUT
)
_GUARD_COMMAND = (
    f"[ -x <interpreter> ] || {{ echo {shlex.quote(_GUARD_MISSING)} >&2; exit 2; }}; "
    f"[ -f <guard-script> ] || {{ echo {shlex.quote(_GUARD_MISSING)} >&2; exit 2; }}; "
    f"<same-interpreter> <same-guard-script> || {{ echo {shlex.quote(_GUARD_FAILED)} >&2; exit 2; }}"
)


def _command_pattern(template: str) -> re.Pattern:
    pieces = re.split("(" + "|".join(_COMMAND_PARTS) + ")", template)
    return re.compile("".join(_COMMAND_PARTS.get(piece, re.escape(piece)) for piece in pieces))


_GUARD_PATTERN = _command_pattern(_GUARD_COMMAND)


@dataclass(frozen=True)
class HandlerTemplate:
    event: str
    matcher: str | None
    keys: dict
    command: re.Pattern
    is_guard: bool = False


def _guard_template(condition: str) -> HandlerTemplate:
    return HandlerTemplate(
        event="PreToolUse",
        matcher="Bash",
        keys={"type": "command", "if": condition, "timeout": 10, "onFailure": "block"},
        command=_GUARD_PATTERN,
        is_guard=True,
    )


HANDLER_TEMPLATES = (
    HandlerTemplate(
        event="SessionStart",
        matcher=None,
        keys={"type": "command"},
        command=_command_pattern(
            f'[ ! -f {_RUN_PHASE} ] || "<double-quoted>" {_RUN_PHASE} check-updates '
            '--target "$CLAUDE_PROJECT_DIR"'
        ),
    ),
    HandlerTemplate(
        event="Stop",
        matcher=None,
        keys={"type": "command", "timeout": 10, "statusMessage": "Finish-check: anything left undone?"},
        command=_command_pattern(f'[ ! -f {_FINISH_CHECK} ] || "<double-quoted>" {_FINISH_CHECK}'),
    ),
    HandlerTemplate(
        event="PostToolUse",
        matcher="mcp__.*",
        keys={"type": "command"},
        command=_command_pattern(f"[ ! -f {_BOARD_CONFIG} ] || [ ! -f {_BOARD_CAPTURE} ] || node {_BOARD_CAPTURE}"),
    ),
    _guard_template("Bash(git *)"),
    _guard_template("Bash(gh *)"),
)


@dataclass(frozen=True)
class Handlers:
    non_guard: list
    guard: list
    unrecognized: list


@dataclass(frozen=True)
class Classification:
    deletable: list
    kept_modified: list
    kept_unknown: list
    kept_unsafe: list


def matching_template(event: str, matcher, handler: dict) -> HandlerTemplate | None:
    command = handler.get("command")
    if not isinstance(command, str):
        return None
    keys = {name: value for name, value in handler.items() if name != "command"}
    for template in HANDLER_TEMPLATES:
        if template.event != event or template.matcher != matcher or template.keys != keys:
            continue
        if template.command.fullmatch(command):
            return template
    return None


def classify_handlers(settings) -> Handlers:
    found = Handlers(non_guard=[], guard=[], unrecognized=[])
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks, dict):
        return found
    for event, groups in hooks.items():
        for group_index, group in enumerate(groups if isinstance(groups, list) else []):
            handlers = group.get("hooks") if isinstance(group, dict) else None
            for handler_index, handler in enumerate(handlers if isinstance(handlers, list) else []):
                if not isinstance(handler, dict):
                    continue
                locator = f"hooks.{event}[{group_index}].hooks[{handler_index}]"
                template = matching_template(event, group.get("matcher"), handler)
                if template is None:
                    command = str(handler.get("command", ""))
                    if any(marker in command for marker in STUDIO_HANDLER_MARKERS):
                        found.unrecognized.append(locator)
                elif template.is_guard:
                    found.guard.append(locator)
                else:
                    found.non_guard.append(locator)
    return found


def installed_path(key: str) -> str:
    if key.startswith(".claude/"):
        return key
    return f"{SOURCE_ROOT}/{key}"


def deletion_root_of(path: str) -> str | None:
    for root in DELETION_ROOTS:
        if path.startswith(root + "/"):
            return root
    return None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_regular_file(path: Path) -> bool:
    return stat.S_ISREG(os.lstat(path).st_mode)


def _settings_refusal(project: Path) -> tuple[object, str | None]:
    path = project / SETTINGS_FILE
    if not os.path.lexists(path):
        return None, None
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError):
        return None, "settings_not_json"


def _manifest_refusal(project: Path) -> tuple[dict, str | None]:
    path = project / MANIFEST_FILE
    if not os.path.lexists(path):
        return {}, None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, "manifest_invalid"
    if not isinstance(manifest, dict):
        return {}, "manifest_invalid"
    for digest in manifest.values():
        if not isinstance(digest, str) or not DIGEST_PATTERN.fullmatch(digest):
            return {}, "manifest_invalid"
    return manifest, None


def _key_refusal(manifest: dict) -> str | None:
    for key in sorted(manifest):
        components = key.split("/")
        if key.startswith("/") or "\\" in key or any(part in ("", ".", "..") for part in components):
            return f"manifest_key_invalid:{key}"
    return None


def _leading_directories(path: str, skip: int) -> list[str]:
    components = path.split("/")
    return ["/".join(components[:count]) for count in range(skip + 1, len(components))]


def _symlink_refusal(project: Path, manifest: dict) -> str | None:
    directories = []
    for root in DELETION_ROOTS:
        directories.extend(_leading_directories(root, 0))
        directories.append(root)
    for key in sorted(manifest):
        path = installed_path(key)
        root = deletion_root_of(path)
        if root is not None:
            directories.extend(_leading_directories(path, len(root.split("/"))))
    for directory in directories:
        if (project / directory).is_symlink():
            return f"symlinked_ancestor:{directory}"
    return None


def engine_self_check(engine_dir: Path, project: Path, output_root: Path) -> str | None:
    report, _exit_code = pin.where(engine_dir, project, output_root)
    if report["verified"] is not True:
        return "engine_self_check:where_unverified"
    if Path(output_root).resolve() != (project / ".studio" / "output").resolve():
        return "engine_self_check:output_root"
    try:
        body = served_prompts.served_body(engine_dir, "forge")
    except (OSError, ValueError):
        body = ""
    if not body.strip():
        return "engine_self_check:prompt_forge"
    return None


def classify(project: Path, manifest: dict) -> Classification:
    found = Classification(deletable=[], kept_modified=[], kept_unknown=[], kept_unsafe=[])
    entries = {installed_path(key): digest.lower() for key, digest in manifest.items()}
    for path, digest in entries.items():
        full = project / path
        if not os.path.lexists(full):
            continue
        if deletion_root_of(path) is None or not _is_regular_file(full):
            found.kept_unsafe.append(path)
        elif _sha256(full) == digest:
            found.deletable.append(path)
        else:
            found.kept_modified.append(path)
    for root in DELETION_ROOTS:
        for directory, subdirectories, files in os.walk(project / root):
            linked = [name for name in subdirectories if (Path(directory) / name).is_symlink()]
            for name in files + linked:
                path = (Path(directory) / name).relative_to(project).as_posix()
                if path not in entries:
                    found.kept_unknown.append(path)
    for paths in (found.deletable, found.kept_modified, found.kept_unknown, found.kept_unsafe):
        paths.sort()
    return found


def _names_legacy_studio(path: Path, names: set) -> bool:
    if not _is_regular_file(path):
        return False
    text = path.read_bytes().decode("utf-8", errors="replace")
    return any(name in text for name in names)


def customized_entry_points(project: Path, manifest: dict, found: Classification) -> list[str]:
    owned = [path for path in map(installed_path, manifest) if path.startswith(ENTRY_POINT_ROOTS)]
    names = {SOURCE_ROOT, "run_phase.py", *owned, *(path.rsplit("/", 1)[1] for path in owned)}
    customized = [path for path in found.kept_modified if path.startswith(ENTRY_POINT_ROOTS)]
    for path in found.kept_unknown:
        if path.startswith(ENTRY_POINT_ROOTS) and _names_legacy_studio(project / path, names):
            customized.append(path)
    return sorted(customized)


def observation_matches(project: Path, tag: str) -> bool:
    located = pin._git(project, "rev-parse", "--absolute-git-dir")
    if located.returncode != 0:
        return False
    git_directory = located.stdout.strip()
    try:
        lines = (Path(git_directory) / OBSERVATION_FILE).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False
    return lines == [f"engine {tag}", f"git-dir {git_directory}"]


def _agents_md(project: Path, cleanup_runs: bool) -> str:
    agents = project / "AGENTS.md"
    try:
        lines = agents.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return "absent"
    if pin.AGENTS_LINE in lines:
        return "rewritten"
    if LEGACY_AGENTS_LINE not in lines:
        return "unrecognized"
    return "rewritten" if cleanup_runs else "waiting"


def _report(status: str, tag: str, agents_md: str, **fields) -> dict:
    report = {
        "schema": 1, "status": status, "pin": tag,
        "deleted": [], "kept_modified": [], "kept_unknown": [], "kept_unsafe": [],
        "settings_removed": [], "settings_unrecognized": [],
        "agents_md": agents_md, "waiting_for": [], "refused_because": None, "preserved_mismatch": [],
    }
    report.update(fields)
    return report


def plan(project: Path, engine_dir: Path, output_root: Path, requested_tag: str | None) -> tuple[dict, int]:
    project = Path(project)
    pinned_tag = pin.tag_pin(project)
    marker = pin.engine_marker(engine_dir)
    tag = requested_tag or pinned_tag or (marker["tag"] if marker is not None else None)
    if tag is None or not pin.PIN_PATTERN.fullmatch(tag):
        raise ValueError("migrate needs --to <tag> naming one release tag when it does not run from a pinned engine")

    settings, settings_refusal = _settings_refusal(project)
    manifest, manifest_refusal = _manifest_refusal(project)
    refusal = (
        settings_refusal
        or manifest_refusal
        or _key_refusal(manifest)
        or _symlink_refusal(project, manifest)
        or pin.pin_eligibility(project)
        or ("pin_differs" if pinned_tag is not None and tag != pinned_tag else None)
        or engine_self_check(Path(engine_dir), project, output_root)
    )
    if refusal is not None:
        return _report("refused", tag, _agents_md(project, False), refused_because=refusal), REFUSED_EXIT

    found = classify(project, manifest)
    handlers = classify_handlers(settings)
    observed = observation_matches(project, tag)
    entry_points = customized_entry_points(project, manifest, found)
    cleanup_runs = observed and not entry_points
    waiting_for = [] if observed else [OBSERVATION_WAIT]
    waiting_for.extend(ENTRY_POINT_WAIT + path for path in entry_points)
    report = _report(
        "planned", tag, _agents_md(project, cleanup_runs),
        deleted=found.deletable if cleanup_runs else [],
        kept_modified=found.kept_modified,
        kept_unknown=found.kept_unknown,
        kept_unsafe=found.kept_unsafe,
        settings_removed=sorted(handlers.non_guard + (handlers.guard if observed else [])),
        settings_unrecognized=handlers.unrecognized,
        waiting_for=waiting_for,
    )
    return report, PLANNED_EXIT
