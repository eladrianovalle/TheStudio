from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import pin
import served_prompts
from gate_routes import file_digest

DELETION_ROOTS = (".claude/commands", ".claude/workflows", ".studio/source")
ENTRY_POINT_ROOTS = (".claude/commands/", ".claude/workflows/")
SOURCE_ROOT = ".studio/source"
MANIFEST_FILE = Path(".studio") / "MANIFEST.json"
SETTINGS_FILE = Path(".claude") / "settings.local.json"
OBSERVATION_FILE = "studio-guard-observed"
OBSERVATION_WAIT = "plugin_guard_observation"
ENTRY_POINT_WAIT = "customized_entry_point:"
UNRECOGNIZED_HANDLER_WAIT = "unrecognized_handler:"
UPDATE_CHECK_FILE = Path(".studio") / "update-check.json"
UNPRESERVED = (MANIFEST_FILE.as_posix(), pin.PIN_FILE.as_posix(), UPDATE_CHECK_FILE.as_posix())
PRESERVED_DOCUMENT = "CLAUDE.md"
PLANNED_EXIT = 0
POST_CHECK_FAILED_EXIT = 1
DIGEST_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
LEGACY_AGENTS_LINES = (
    "Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/spec`, `/forge`, "
    "`/run-phase` and `/run-studio-phase`, follow the matching file in `.claude/commands/` and use "
    "`.studio/source/run_phase.py`. Those files are a local Studio install: if they are missing, "
    "Studio is not set up in this checkout.",
    "For Studio's `/spec`, `/forge`, `/run-phase` and `/run-studio-phase`, follow the matching "
    "file in `.claude/commands/` and use `.studio/source/run_phase.py`.",
)
OLD_HANDLER_CONTEXT = (
    "An old Studio hook is still registered in .claude/settings.local.json. "
    "Tell the user: run `motora migrate` to retire it."
)
UNRECOGNIZED_HANDLER_CONTEXT = (
    "An old Studio hook that `motora migrate` does not recognize is still registered in "
    ".claude/settings.local.json at {locators}, and migrate leaves it alone. "
    "Tell the user: remove it from that file by hand."
)
OBSERVATION_WAIT_CONTEXT = (
    "Studio's migration in this checkout finishes once a git or gh command has run through the plugin's "
    "guard here. Tell the user: after that, run `motora migrate` again."
)
ENTRY_POINT_WAIT_CONTEXT = (
    "Studio's migration in this checkout waits on commands or workflows customized around the old install: "
    "{paths}. Tell the user: port or delete each one, then run `motora migrate`."
)
FINISH_CONTEXT = "Studio's migration in this checkout is unfinished. Tell the user: run `motora migrate` to finish it."
REFUSED_CONTEXT = (
    "Studio's migration in this checkout is unfinished, and `motora migrate` refuses to run here with "
    "{reason}. Tell the user: {fix} Then run `motora migrate`."
)
REFUSAL_FIXES = {
    "settings_symlinked": (
        "migrate never writes through a link, so remove Studio's old hooks by hand from the file "
        ".claude/settings.local.json links to, and put a regular file in place of the link."
    ),
    "settings_not_json": ".claude/settings.local.json is not valid JSON; fix it.",
    "manifest_invalid": ".studio/MANIFEST.json is not the installer's manifest; restore it from git.",
    "manifest_key_invalid": ".studio/MANIFEST.json is not the installer's manifest; restore it from git.",
    "symlinked_ancestor": (
        "{detail} is a link, and migrate never deletes through one; put a regular directory in its place."
    ),
    "pin_ignored": pin.PIN_IGNORED_FIX,
}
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
    unrecognized_naming_source: list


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
    found = Handlers(non_guard=[], guard=[], unrecognized=[], unrecognized_naming_source=[])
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
                        if SOURCE_ROOT in command:
                            found.unrecognized_naming_source.append(locator)
                elif template.is_guard:
                    found.guard.append(locator)
                else:
                    found.non_guard.append(locator)
    return found


def installed_path(key: str) -> str:
    if key.startswith(".claude/"):
        return key
    return f"{SOURCE_ROOT}/{key}"


def installed_entries(manifest: dict) -> dict[str, str]:
    return {installed_path(key): digest.lower() for key, digest in manifest.items()}


def deletion_root_of(path: str) -> str | None:
    for root in DELETION_ROOTS:
        if path.startswith(root + "/"):
            return root
    return None


def _is_regular_file(path: Path) -> bool:
    return stat.S_ISREG(os.lstat(path).st_mode)


def _settings_refusal(project: Path) -> tuple[object, str | None]:
    path = project / SETTINGS_FILE
    if not os.path.lexists(path):
        return None, None
    if path.is_symlink():
        return None, "settings_symlinked"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(settings, allow_nan=False)
    except (OSError, ValueError):
        return None, "settings_not_json"
    return settings, None


def _manifest_refusal(project: Path) -> tuple[dict, str | None]:
    path = project / MANIFEST_FILE
    if not os.path.lexists(path):
        return {}, None
    manifest = pin._read_json_object(path)
    if manifest is None:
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


def engine_self_check(engine_dir: Path, project: Path, output_root: Path, tag: str) -> str | None:
    report, _exit_code = pin.where(engine_dir, project, output_root)
    if report["verified"] is not True:
        return "engine_self_check:where_unverified"
    if report["tag"] != tag:
        return "engine_self_check:tag"
    if Path(output_root).resolve() != (project / ".studio" / "output").resolve():
        return "engine_self_check:output_root"
    try:
        body = served_prompts.served_body(engine_dir, "forge")
    except (OSError, ValueError):
        body = ""
    if not body.strip():
        return "engine_self_check:prompt_forge"
    return None


def classify(project: Path, entries: dict) -> Classification:
    found = Classification(deletable=[], kept_modified=[], kept_unknown=[], kept_unsafe=[])
    for path, digest in entries.items():
        full = project / path
        if not os.path.lexists(full):
            continue
        if deletion_root_of(path) is None or not _is_regular_file(full):
            found.kept_unsafe.append(path)
        elif file_digest(full) == digest:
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


_PATH_START = r"(?<![A-Za-z0-9._-])"
_FILE_NAME_START = r"(?<![A-Za-z0-9._/-])"
_NAME_END = r"(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_-])"


def _legacy_reference_pattern(owned: list[str]) -> re.Pattern:
    references = [re.escape(SOURCE_ROOT), re.escape("run_phase.py")]
    for path in owned:
        file_name = path.rsplit("/", 1)[1]
        references.append(_PATH_START + re.escape(path) + _NAME_END)
        references.append(_FILE_NAME_START + re.escape(file_name) + _NAME_END)
    return re.compile("|".join(references))


def _names_legacy_studio(path: Path, references: re.Pattern) -> bool:
    if path.is_dir():
        for directory, _subdirectories, files in os.walk(path):
            for name in files:
                if _names_legacy_studio(Path(directory) / name, references):
                    return True
        return False
    if not path.is_file():
        return False
    text = path.read_bytes().decode("utf-8", errors="replace")
    return references.search(text) is not None


def _resolves_into_deletable_files(project_root: Path, path: Path, deletable: list) -> bool:
    try:
        target = Path(os.path.realpath(path)).relative_to(project_root).as_posix()
    except ValueError:
        return False
    return any(deleted == target or deleted.startswith(target + "/") for deleted in deletable)


def _reaches_deletable_files(project: Path, path: str, deletable: list) -> bool:
    project_root = project.resolve()
    start = project / path
    if _resolves_into_deletable_files(project_root, start, deletable):
        return True
    if not start.is_dir():
        return False
    visited = {os.path.realpath(start)}
    for directory, subdirectories, files in os.walk(start, followlinks=True):
        for name in list(subdirectories):
            subdirectory = Path(directory) / name
            if _resolves_into_deletable_files(project_root, subdirectory, deletable):
                return True
            resolved = os.path.realpath(subdirectory)
            if resolved in visited:
                subdirectories.remove(name)
            else:
                visited.add(resolved)
        for name in files:
            if _resolves_into_deletable_files(project_root, Path(directory) / name, deletable):
                return True
    return False


def customized_entry_points(project: Path, entries: dict, found: Classification) -> list[str]:
    owned = [path for path in entries if path.startswith(ENTRY_POINT_ROOTS)]
    references = _legacy_reference_pattern(owned)
    held = found.kept_modified + found.kept_unsafe
    customized = [path for path in held if path.startswith(ENTRY_POINT_ROOTS)]
    for path in found.kept_unknown:
        if not path.startswith(ENTRY_POINT_ROOTS):
            continue
        reaches_deletable = _reaches_deletable_files(project, path, found.deletable)
        if reaches_deletable or _names_legacy_studio(project / path, references):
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


def _refusal_fix(refusal: str) -> str:
    kind, _separator, detail = refusal.partition(":")
    return REFUSAL_FIXES[kind].format(detail=detail)


def session_note(project: Path, tag: str) -> str:
    project = Path(project)
    note = _waiting_note(project, tag)
    if not note:
        return ""
    _settings, _manifest, refusal = _preflight(project)
    if refusal is None:
        return note
    return REFUSED_CONTEXT.format(reason=refusal, fix=_refusal_fix(refusal))


def _waiting_note(project: Path, tag: str) -> str:
    handlers = classify_handlers(pin._read_json_object(project / SETTINGS_FILE))
    if handlers.non_guard:
        return OLD_HANDLER_CONTEXT
    if handlers.unrecognized_naming_source:
        return UNRECOGNIZED_HANDLER_CONTEXT.format(locators=", ".join(handlers.unrecognized_naming_source))
    if not handlers.guard and not os.path.lexists(project / MANIFEST_FILE):
        return ""
    if not observation_matches(project, tag):
        return OBSERVATION_WAIT_CONTEXT
    if handlers.guard:
        return OLD_HANDLER_CONTEXT
    manifest, refusal = _manifest_refusal(project)
    if refusal is None and _key_refusal(manifest) is None:
        entries = installed_entries(manifest)
        entry_points = customized_entry_points(project, entries, classify(project, entries))
        if entry_points:
            return ENTRY_POINT_WAIT_CONTEXT.format(paths=", ".join(entry_points))
    return FINISH_CONTEXT


def _agents_md(project: Path, cleanup_runs: bool) -> str:
    agents = project / "AGENTS.md"
    if agents.is_symlink():
        return "unrecognized"
    try:
        lines = agents.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return "absent"
    if pin.AGENTS_LINE in lines:
        return "rewritten"
    if not any(legacy_line in lines for legacy_line in LEGACY_AGENTS_LINES):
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


@dataclass(frozen=True)
class Survey:
    tag: str
    refusal: str | None
    entries: dict
    found: Classification
    handlers: Handlers
    observed: bool
    entry_points: list

    @property
    def cleanup_runs(self) -> bool:
        return self.observed and not self.entry_points and not self.handlers.unrecognized_naming_source

    @property
    def waiting_for(self) -> list:
        waiting = [] if self.observed else [OBSERVATION_WAIT]
        waiting += [ENTRY_POINT_WAIT + path for path in self.entry_points]
        return waiting + [UNRECOGNIZED_HANDLER_WAIT + locator for locator in self.handlers.unrecognized_naming_source]


def _preflight(project: Path) -> tuple[object, dict, str | None]:
    settings, settings_refusal = _settings_refusal(project)
    manifest, manifest_refusal = _manifest_refusal(project)
    refusal = (
        settings_refusal
        or manifest_refusal
        or _key_refusal(manifest)
        or _symlink_refusal(project, manifest)
        or pin.pin_eligibility(project)
    )
    return settings, manifest, refusal


def survey(project: Path, engine_dir: Path, output_root: Path, requested_tag: str | None) -> Survey:
    pinned_tag = pin.tag_pin(project)
    tag = pin.resolve_tag("migrate", requested_tag or pinned_tag, engine_dir)

    settings, manifest, refusal = _preflight(project)
    refusal = (
        refusal
        or ("pin_differs" if pinned_tag is not None and tag != pinned_tag else None)
        or engine_self_check(Path(engine_dir), project, output_root, tag)
    )
    if refusal is not None:
        nothing = Classification(deletable=[], kept_modified=[], kept_unknown=[], kept_unsafe=[])
        no_handlers = Handlers(non_guard=[], guard=[], unrecognized=[], unrecognized_naming_source=[])
        return Survey(tag, refusal, {}, nothing, no_handlers, observed=False, entry_points=[])

    entries = installed_entries(manifest)
    found = classify(project, entries)
    return Survey(
        tag=tag,
        refusal=None,
        entries=entries,
        found=found,
        handlers=classify_handlers(settings),
        observed=observation_matches(project, tag),
        entry_points=customized_entry_points(project, entries, found),
    )


def _refusal_report(project: Path, surveyed: Survey) -> tuple[dict, int]:
    if surveyed.refusal == "pin_ignored":
        print(f"motora migrate: pin_ignored: {pin.PIN_IGNORED_FIX}", file=sys.stderr)
    report = _report("refused", surveyed.tag, _agents_md(project, False), refused_because=surveyed.refusal)
    return report, pin.REFUSED_EXIT


def _survey_report(project: Path, surveyed: Survey, status: str) -> dict:
    found = surveyed.found
    handlers = surveyed.handlers
    return _report(
        status, surveyed.tag, _agents_md(project, surveyed.cleanup_runs),
        deleted=list(found.deletable) if surveyed.cleanup_runs else [],
        kept_modified=list(found.kept_modified),
        kept_unknown=list(found.kept_unknown),
        kept_unsafe=list(found.kept_unsafe),
        settings_removed=sorted(handlers.non_guard + (handlers.guard if surveyed.observed else [])),
        settings_unrecognized=list(handlers.unrecognized),
        waiting_for=surveyed.waiting_for,
    )


def plan(project: Path, engine_dir: Path, output_root: Path, requested_tag: str | None) -> tuple[dict, int]:
    project = Path(project)
    surveyed = survey(project, engine_dir, output_root, requested_tag)
    if surveyed.refusal is not None:
        return _refusal_report(project, surveyed)
    return _survey_report(project, surveyed, "planned"), PLANNED_EXIT


def preserved_digests(project: Path) -> dict[str, str]:
    digests = {}
    for directory, subdirectories, files in os.walk(project / ".studio"):
        relative_directory = Path(directory).relative_to(project).as_posix()
        if relative_directory == SOURCE_ROOT:
            subdirectories.clear()
            continue
        linked = [name for name in subdirectories if (Path(directory) / name).is_symlink()]
        for name in files + linked:
            path = Path(directory) / name
            relative = f"{relative_directory}/{name}"
            if relative in UNPRESERVED:
                continue
            if path.is_symlink():
                digests[relative] = "link to " + os.readlink(path)
            elif _is_regular_file(path):
                digests[relative] = file_digest(path)
    document = project / PRESERVED_DOCUMENT
    if document.is_symlink():
        digests[PRESERVED_DOCUMENT] = "link to " + os.readlink(document)
    elif document.is_file():
        digests[PRESERVED_DOCUMENT] = file_digest(document)
    return digests


def _preserved_mismatch(before: dict, after: dict) -> list[str]:
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def _is_retired(event: str, matcher, handler, guards: bool) -> bool:
    if not isinstance(handler, dict):
        return False
    template = matching_template(event, matcher, handler)
    return template is not None and template.is_guard == guards


def without_studio_handlers(settings, guards: bool):
    remaining = copy.deepcopy(settings)
    hooks = remaining.get("hooks") if isinstance(remaining, dict) else None
    if not isinstance(hooks, dict):
        return remaining
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                kept_groups.append(group)
                continue
            kept_handlers = [
                handler for handler in handlers if not _is_retired(event, group.get("matcher"), handler, guards)
            ]
            if kept_handlers or not handlers:
                group["hooks"] = kept_handlers
                kept_groups.append(group)
        if kept_groups or not groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    return remaining


def _remove_handlers(project: Path, guards: bool) -> None:
    path = project / SETTINGS_FILE
    if not os.path.lexists(path):
        return
    settings = json.loads(path.read_text(encoding="utf-8"))
    remaining = without_studio_handlers(settings, guards)
    if remaining != settings:
        pin.write_through_rename(path, (json.dumps(remaining, indent=2) + "\n").encode("utf-8"))


def _ancestors_are_directories(project: Path, path: str) -> bool:
    try:
        return all(stat.S_ISDIR(os.lstat(project / directory).st_mode) for directory in _leading_directories(path, 0))
    except OSError:
        return False


def _identity(status: os.stat_result) -> tuple:
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


def _unlink_if_unchanged(project: Path, path: str, digest: str) -> str | None:
    full = project / path
    try:
        descriptor = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return "kept_unsafe"
    try:
        hashed = os.fstat(descriptor)
        if not stat.S_ISREG(hashed.st_mode):
            return "kept_unsafe"
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            current = hashlib.sha256(handle.read()).hexdigest()
    finally:
        os.close(descriptor)
    if not _ancestors_are_directories(project, path):
        return "kept_unsafe"
    if current != digest:
        return "kept_modified"
    try:
        found_now = os.lstat(full)
    except OSError:
        return "kept_unsafe"
    if not stat.S_ISREG(found_now.st_mode):
        return "kept_unsafe"
    if _identity(found_now) != _identity(hashed):
        return "kept_modified"
    os.unlink(full)
    return None


def _remove_empty_directories(project: Path, kept: set) -> None:
    for root in DELETION_ROOTS:
        if not _ancestors_are_directories(project, f"{root}/entry"):
            continue
        for directory, _subdirectories, _files in os.walk(project / root, topdown=False):
            relative = Path(directory).relative_to(project).as_posix()
            if relative not in kept and not os.listdir(directory):
                os.rmdir(directory)


def _rewrite_agents_line(project: Path) -> None:
    agents = project / "AGENTS.md"
    if agents.is_symlink():
        return
    try:
        with agents.open(encoding="utf-8", newline="") as handle:
            lines = handle.read().splitlines(keepends=True)
    except (OSError, ValueError):
        return
    rewritten = []
    for line in lines:
        text = line.rstrip("\r\n")
        if text in LEGACY_AGENTS_LINES:
            line = pin.AGENTS_LINE + line[len(text):]
        rewritten.append(line)
    if rewritten != lines:
        pin.write_through_rename(agents, "".join(rewritten).encode("utf-8"))


def _delete_verified_files(project: Path, surveyed: Survey, report: dict) -> bool:
    deleted = []
    changed_entry_point = None
    for path in surveyed.found.deletable:
        kept_as = _unlink_if_unchanged(project, path, surveyed.entries[path])
        if kept_as is None:
            deleted.append(path)
            continue
        report[kept_as] = sorted(report[kept_as] + [path])
        if path.startswith(ENTRY_POINT_ROOTS):
            changed_entry_point = path
            break
    report["deleted"] = deleted
    if changed_entry_point is not None:
        report.update(
            status="pending",
            agents_md=_agents_md(project, False),
            waiting_for=report["waiting_for"] + [ENTRY_POINT_WAIT + changed_entry_point],
        )
        return False
    _remove_empty_directories(project, set(report["kept_unsafe"]))
    _rewrite_agents_line(project)
    return True


def _remove_legacy_records(project: Path) -> None:
    for record in (MANIFEST_FILE, UPDATE_CHECK_FILE):
        full = project / record
        if not _ancestors_are_directories(project, record.as_posix()):
            continue
        if os.path.islink(full) or os.path.isfile(full):
            os.unlink(full)


def _no_interruption(step: str) -> None:
    return None


def run(project: Path, engine_dir: Path, output_root: Path, requested_tag: str | None,
        after_step=_no_interruption) -> tuple[dict, int]:
    project = Path(project)
    preserved = preserved_digests(project)
    surveyed = survey(project, engine_dir, output_root, requested_tag)
    if surveyed.refusal is not None:
        return _refusal_report(project, surveyed)
    report = _survey_report(project, surveyed, "pending" if surveyed.waiting_for else "migrated")

    if pin.tag_pin(project) is None:
        pin.write_pin(project, surveyed.tag)
    after_step("A")
    _remove_handlers(project, guards=False)
    after_step("S1")
    if surveyed.observed:
        _remove_handlers(project, guards=True)
    after_step("S2")
    cleanup_finished = surveyed.cleanup_runs and _delete_verified_files(project, surveyed, report)
    after_step("S3")
    if cleanup_finished:
        _remove_legacy_records(project)
    after_step("S4")

    mismatch = _preserved_mismatch(preserved, preserved_digests(project))
    if mismatch:
        report.update(status="post-check-failed", preserved_mismatch=mismatch)
        return report, POST_CHECK_FAILED_EXIT
    return report, PLANNED_EXIT
