from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Dict, Iterator, List, Optional, Tuple

from config_loading import tomllib

SOURCE_FILES = [
    "LICENSE",
    "run_phase.py",
    "run_phase_roles.py",
    "role_overrides.py",
    "persona_overrides.py",
    "decision_points.py",
    "findings.py",
    "verifier.py",
    "question_mode.py",
    "scopes.py",
    "design_mandate.py",
    "cleanup.py",
    "rerun.py",
    "verdict.py",
    "install.py",
    "offload.py",
    "clarity.py",
    "setup.py",
    "impl_loop.py",
    "gate_routes.py",
    "forge.py",
    "pin.py",
    "served_prompts.py",
    "code_comments.py",
    "forge_loop.mjs",
    "forge_host.mjs",
    "forge_codex.mjs",
    "forge_claude.mjs",
    "board/adapter_file.mjs",
    "board/adapter_miro.mjs",
    "board/build_spec.mjs",
    "board/capture.mjs",
    "board/cli.mjs",
    "board/comments.mjs",
    "board/config.mjs",
    "board/core.mjs",
    "board/mirror.mjs",
    "config_loading.py",
    "stats.py",
    "obligations.py",
    "spec_rules.py",
    "session.py",
    "message_lint.py",
    "packs.py",
    "repeats.py",
    "repeats_judge.py",
    "studio.manifest.json",
    "validators/__init__.py",
    "validators/document_validator.py",
    "validators/code_validator.py",
    "integrations/__init__.py",
    "integrations/slack_digest.py",
    "config/scopes.toml",
    "config/studio_settings.toml",
    "config/implementation_loop.toml",
    "docs/STUDIO_BRIDGE_TEMPLATE.md",
    "docs/CODING_PRINCIPLES.md",
    "docs/BOARD_BUILD.md",
    "docs/DESIGN_BOARD.md",
    "docs/DESIGN_LEDGER.md",
    "docs/SCOPES_GUIDE.md",
]

ROLE_PACK_GLOB = "role_packs/*.json"
PROMPT_DOC_GLOB = "docs/role_prompts/*.md"
PACK_JSON_GLOB = "packs/*/pack.json"
PACK_DOC_GLOB = "packs/*/*.md"

RETIRED_SLASH_COMMANDS = [
    "studio-implement.md",
]

SLASH_COMMANDS = [
    "run-phase.md",
    "run-studio-phase.md",
    "unstale.md",
    "studio-update.md",
    "detest.md",
    "offload.md",
    "studio-setup.md",
    "forge.md",
    "smoke.md",
    "spec.md",
    "handoff.md",
    "message-draft.md",
    "correct.md",
    "sprint-review.md",
    "create-verification-skill.md",
    "maintain-verification-skill.md",
    "board.md",
]

WORKFLOW_FILES = [
    "implementation-loop.js",
    "finding-verifier.js",
]

_SENTINEL_BEGIN = "<!-- STUDIO:CODING_PRINCIPLES:BEGIN -->"
_SENTINEL_END = "<!-- STUDIO:CODING_PRINCIPLES:END -->"


def _get_studio_root() -> Path:
    return Path(__file__).resolve().parent


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _git_info(studio_root: Path) -> dict:
    info: dict = {}
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%H %aI"],
            cwd=studio_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split(" ", 1)
            info["commit"] = parts[0]
            info["commit_date"] = parts[1] if len(parts) > 1 else ""
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return info


def _resolve_source_dir(
    target: Path, studio_dir: Optional[Path]
) -> Tuple[Path, Optional[str]]:
    if studio_dir is not None:
        return studio_dir, None

    root = _get_studio_root()
    snapshot = (target / ".studio" / "source").resolve()
    if root.resolve() != snapshot:
        return root, None

    upstream = (
        "Re-run from the upstream repo instead: "
        f"python studio/run_phase.py check-install --target {target}"
    )
    version_path = target / ".studio" / "VERSION"
    try:
        version = json.loads(version_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return root, (
            "running from the installed snapshot and VERSION is unreadable; "
            f"cannot compare against live source. {upstream}"
        )

    source_path = version.get("source_path")
    if not source_path:
        return root, (
            "running from the installed snapshot and VERSION has no "
            f"source_path; cannot compare against live source. {upstream}"
        )

    live = Path(source_path)
    if live.resolve() == snapshot or not (live / "run_phase.py").is_file():
        return root, (
            "running from the installed snapshot and the recorded source_path "
            f"({source_path}) is missing, moved, or points back to the "
            f"snapshot; cannot compare against live source. {upstream}"
        )
    return live, None


def _recorded_upstream_source(version_path: Path, snapshot: Path) -> Optional[Path]:
    try:
        version = json.loads(version_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    sp = version.get("source_path")
    if not sp:
        return None
    p = Path(sp)
    if p.resolve() == snapshot or not (p / "run_phase.py").is_file():
        return None
    return p


def _git_out(repo: Path, *args: str) -> Optional[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, check=True,
        )
    except (subprocess.CalledProcessError, OSError):
        return None
    return result.stdout.strip()


def _default_branch_ref(repo: Path) -> Optional[str]:
    for ref in ("main", "master"):
        if _git_out(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}") is not None:
            return ref
    for ref in ("origin/main", "origin/master"):
        if _git_out(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{ref}") is not None:
            return ref
    return None


@dataclass(frozen=True)
class SourceStaleness:
    is_stale: bool
    behind: int
    remote_ref: Optional[str]
    fetched: bool
    reason: Optional[str]


def _default_branch_ref_local(repo: Path) -> Optional[str]:
    for ref in ("main", "master"):
        if _git_out(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}") is not None:
            return ref
    return None


def _git_fetch(repo: Path, branch: str, *, timeout: float) -> bool:
    try:
        subprocess.run(
            ["git", "-C", str(repo), "fetch", "origin", branch],
            capture_output=True, text=True, check=True, timeout=timeout,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return False
    return True


def _source_staleness(
    repo: Path, *, fetch: bool = True, timeout: float = 5.0
) -> SourceStaleness:
    branch = _default_branch_ref_local(repo)
    if branch is None:
        return SourceStaleness(
            is_stale=False, behind=0, remote_ref=None, fetched=False,
            reason="no local main/master branch (detached HEAD or not a git repo)",
        )

    remote_ref = f"origin/{branch}"

    fetched = False
    if fetch:
        fetched = _git_fetch(repo, branch, timeout=timeout)

    origin_ref_exists = _git_out(
        repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote_ref}"
    ) is not None
    if not origin_ref_exists:
        return SourceStaleness(
            is_stale=False, behind=0, remote_ref=None, fetched=fetched,
            reason=f"no {remote_ref} tracking ref (origin not configured or unreachable)",
        )

    counts = _git_out(
        repo, "rev-list", "--left-right", "--count", f"{branch}...{remote_ref}"
    )
    if counts is None:
        return SourceStaleness(
            is_stale=False, behind=0, remote_ref=remote_ref, fetched=fetched,
            reason=f"could not compare {branch} against {remote_ref}",
        )

    fields = counts.split()
    behind = int(fields[1]) if len(fields) == 2 else 0

    reason = None
    if fetch and not fetched:
        reason = f"could not fetch {remote_ref}; compared against cached refs"

    return SourceStaleness(
        is_stale=behind > 0,
        behind=behind,
        remote_ref=remote_ref,
        fetched=fetched,
        reason=reason,
    )


def _source_auto_pull_enabled(source_dir: Path) -> bool:
    top = _git_out(source_dir, "rev-parse", "--show-toplevel")
    if top is None:
        return False
    config_path = Path(top) / ".studio" / "update.toml"
    if not config_path.is_file():
        return False
    try:
        with config_path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return False
    section = data.get("update")
    return bool(section.get("auto_pull_source", False)) if isinstance(section, dict) else False


@dataclass(frozen=True)
class SourcePull:
    pulled: bool
    reason: Optional[str]
    new_head: Optional[str]


def _fast_forward_source(source_dir: Path, staleness: SourceStaleness) -> SourcePull:
    branch = _default_branch_ref_local(source_dir)
    if branch is None:
        return SourcePull(False, "source has no local default branch", None)

    current = _git_out(source_dir, "rev-parse", "--abbrev-ref", "HEAD")
    if current != branch:
        where = current if current is not None else "a detached HEAD"
        return SourcePull(
            False, f"source HEAD is on {where}, not the default branch {branch}", None
        )

    if _git_out(source_dir, "status", "--porcelain"):
        return SourcePull(False, "source working tree has uncommitted changes", None)

    remote_ref = staleness.remote_ref
    if _git_out(source_dir, "merge", "--ff-only", remote_ref) is None:
        return SourcePull(
            False, f"source has diverged from {remote_ref} (not fast-forwardable)", None
        )

    new_head = _git_out(source_dir, "rev-parse", "--short", "HEAD")
    return SourcePull(True, None, new_head)


UPDATE_CHECK_CACHE = "update-check.json"
UPDATE_CHECK_SENTINEL = "update-check.off"
FINISH_CHECK_SENTINEL = "finish-check.off"
UPDATE_CHECK_TTL_SECONDS = 24 * 3600
UPDATE_ADDITIONAL_CONTEXT = (
    "A Studio update is available upstream. Tell the user: run /studio-update "
    "to refresh the installed Studio copy."
)


@dataclass(frozen=True)
class UpdateCheck:
    should_notify: bool
    reason: Optional[str]


def _load_update_cache(target: Path) -> Dict:
    cache_path = target / ".studio" / UPDATE_CHECK_CACHE
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if not isinstance(data.get("last_check"), (int, float)):
        return {}
    for key in ("source_commit", "notified_commit"):
        if key in data and not isinstance(data[key], (str, type(None))):
            return {}
    return data


def _write_update_cache(target: Path, cache: Dict) -> None:
    cache_path = target / ".studio" / UPDATE_CHECK_CACHE
    try:
        cache_path.write_text(
            json.dumps(cache, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def compute_update_check(
    target: Path, *, now: Optional[float] = None, fetch_timeout: float = 5.0
) -> UpdateCheck:
    now = now if now is not None else time.time()

    studio_dir = target / ".studio"

    if (studio_dir / UPDATE_CHECK_SENTINEL).exists():
        return UpdateCheck(should_notify=False, reason="disabled")

    try:
        version = json.loads(
            (studio_dir / "VERSION").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError, ValueError):
        return UpdateCheck(should_notify=False, reason="VERSION unreadable")
    installed_commit = version.get("commit")
    if not installed_commit or installed_commit == "unknown":
        return UpdateCheck(
            should_notify=False, reason="installed commit missing or unknown"
        )

    source_dir, warning = _resolve_source_dir(target, None)
    if warning:
        return UpdateCheck(should_notify=False, reason=warning)

    branch = _default_branch_ref_local(source_dir) or "main"
    remote_ref = f"refs/remotes/origin/{branch}"

    cache = _load_update_cache(target)
    fresh = (
        "source_commit" in cache
        and now - cache.get("last_check", 0) < UPDATE_CHECK_TTL_SECONDS
    )
    if fresh:
        source_commit = cache["source_commit"]
        did_fetch = False
    else:
        _git_fetch(source_dir, branch, timeout=fetch_timeout)
        did_fetch = True
        source_commit = _git_out(
            source_dir, "rev-parse", "--verify", "--quiet", remote_ref
        )

    if source_commit is None:
        return UpdateCheck(
            should_notify=False,
            reason=f"could not resolve {remote_ref} (offline or no origin)",
        )

    update_available = source_commit != installed_commit
    should_notify = update_available and source_commit != cache.get(
        "notified_commit"
    )

    _write_update_cache(
        target,
        {
            "last_check": now if did_fetch else cache.get("last_check", now),
            "source_commit": source_commit,
            "notified_commit": (
                source_commit if should_notify else cache.get("notified_commit")
            ),
        },
    )

    reason = None if should_notify else (
        "up to date" if not update_available else "already notified"
    )
    return UpdateCheck(should_notify=should_notify, reason=reason)


_HOOK_MARKER = "check-updates"


def _hook_command() -> str:
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/run_phase.py"'
    return (
        f'[ ! -f {script} ] || "{sys.executable}" {script} '
        f'check-updates --target "$CLAUDE_PROJECT_DIR"'
    )


def _merge_hook_entry(
    target: Path,
    *,
    event: str,
    marker: str,
    label: str,
    handlers: list,
    enabled: bool,
    matcher: Optional[str] = None,
) -> bool:
    settings_path = target / ".claude" / "settings.local.json"

    if settings_path.exists():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except (json.JSONDecodeError, ValueError):
            print(
                f"  WARNING: {settings_path} is not a JSON object; "
                f"left it untouched and skipped the {label}."
            )
            return False
    else:
        data = {}

    if "hooks" in data and not isinstance(data["hooks"], dict):
        print(
            f"  WARNING: {settings_path} has a non-object 'hooks'; "
            f"left it untouched and skipped the {label}."
        )
        return False
    hooks = data.setdefault("hooks", {})
    if event in hooks and not isinstance(hooks[event], list):
        print(
            f"  WARNING: {settings_path} has a non-list 'hooks.{event}'; "
            f"left it untouched and skipped the {label}."
        )
        return False
    entries = hooks.setdefault(event, [])

    our_index = None
    for index, existing in enumerate(entries):
        commands = (inner.get("command", "") for inner in existing.get("hooks", []))
        if any(marker in command for command in commands):
            our_index = index
            break

    if our_index is None and not enabled:
        return True

    new_group = {"hooks": handlers}
    if matcher is not None:
        new_group["matcher"] = matcher

    if our_index is None:
        entries.append(new_group)
    else:
        our_group = entries[our_index]
        our_group["hooks"] = [
            inner
            for inner in our_group["hooks"]
            if marker not in inner.get("command", "")
        ]
        if our_group["hooks"]:
            if enabled:
                entries.append(new_group)
        elif enabled:
            entries[our_index] = new_group
        else:
            del entries[our_index]

    if not entries:
        hooks.pop(event, None)
    if not hooks:
        data.pop("hooks", None)

    settings_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        settings_path.write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        return False
    return True


def _install_sessionstart_hook(target: Path, *, enabled: bool) -> None:
    _merge_hook_entry(
        target,
        event="SessionStart",
        marker=_HOOK_MARKER,
        label="update-check hook",
        handlers=[{"type": "command", "command": _hook_command()}],
        enabled=enabled,
    )


_FINISH_CHECK_MARKER = "finish_check.py"


def _finish_check_command() -> str:
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/finish_check.py"'
    return f'[ ! -f {script} ] || "{sys.executable}" {script}'


def _install_stop_hook(target: Path, *, enabled: bool) -> None:
    script = target / ".studio" / "source" / "finish_check.py"
    enabled = enabled and script.is_file()
    _merge_hook_entry(
        target,
        event="Stop",
        marker=_FINISH_CHECK_MARKER,
        label="finish-check hook",
        handlers=[{
            "type": "command",
            "command": _finish_check_command(),
            "timeout": 10,
            "statusMessage": "Finish-check: anything left undone?",
        }],
        enabled=enabled,
    )


_BOARD_CAPTURE_MARKER = "board/capture.mjs"


def _board_capture_command() -> str:
    config = '"$CLAUDE_PROJECT_DIR/.studio/board.json"'
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/board/capture.mjs"'
    return f"[ ! -f {config} ] || [ ! -f {script} ] || node {script}"


def _install_board_capture_hook(target: Path) -> None:
    _merge_hook_entry(
        target,
        event="PostToolUse",
        marker=_BOARD_CAPTURE_MARKER,
        label="board capture hook",
        handlers=[{"type": "command", "command": _board_capture_command()}],
        enabled=(target / ".studio" / "board.json").is_file()
        and (target / ".studio" / "source" / "board" / "capture.mjs").is_file(),
        matcher="mcp__.*",
    )


def _copy_finish_check(studio_dir: Path, target: Path) -> None:
    _copy_unmanifested_script(studio_dir, target, "finish_check.py")


def _copy_unmanifested_script(studio_dir: Path, target: Path, name: str) -> Optional[Path]:
    src = studio_dir / name
    if not src.is_file():
        return
    dst = target / ".studio" / "source" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() or not src.samefile(dst):
        shutil.copy2(src, dst)
    return dst


def _copy_command_guard(studio_dir: Path, target: Path) -> Optional[Path]:
    return _copy_unmanifested_script(studio_dir, target, "command_guard.py")


def _command_guard_repair(target: Path, script: Path) -> str:
    python = shlex.quote(sys.executable)
    quoted_target = shlex.quote(str(target))
    if script == target / "studio" / "command_guard.py":
        run_phase = shlex.quote(str(target / "studio" / "run_phase.py"))
        return f"{python} {run_phase} install-guard --target {quoted_target}"
    run_phase = shlex.quote(str(target / ".studio" / "source" / "run_phase.py"))
    return f"/studio-update, or {python} {run_phase} update --target {quoted_target}"


def _command_guard_command(target: Path, script: Path) -> str:
    settings = target / ".claude" / "settings.local.json"
    repair = _command_guard_repair(target, script)
    ways_out = (
        f"To repair it, re-run Studio's update: {repair}. To remove the guard instead, the "
        f"user deletes the command guard entries naming command_guard.py from {settings}."
    )

    def missing_message(path: str) -> str:
        return (
            f"Studio guard (missing): {path} is missing, so this command was stopped instead "
            f"of going through unchecked. {ways_out}"
        )

    failed_message = (
        "Studio guard (failed): the guard itself failed, with its error above, so this "
        f"command was stopped instead of going through unchecked. {ways_out}"
    )
    python = shlex.quote(sys.executable)
    quoted_script = shlex.quote(str(script))
    return (
        f"[ -x {python} ] || {{ echo {shlex.quote(missing_message(sys.executable))} >&2; exit 2; }}; "
        f"[ -f {quoted_script} ] || {{ echo {shlex.quote(missing_message(str(script)))} >&2; exit 2; }}; "
        f"{python} {quoted_script} || {{ echo {shlex.quote(failed_message)} >&2; exit 2; }}"
    )


def _install_command_guard_hook(target: Path, script: Path) -> bool:
    command = _command_guard_command(target, script)
    return _merge_hook_entry(
        target,
        event="PreToolUse",
        marker="Studio guard (failed):",
        label="command guard",
        handlers=[
            {
                "type": "command",
                "command": command,
                "if": pattern,
                "timeout": 10,
                "onFailure": "block",
            }
            for pattern in ("Bash(git *)", "Bash(gh *)")
        ],
        enabled=True,
        matcher="Bash",
    )


@contextmanager
def _source_at_default_branch(
    studio_dir: Path, enabled: bool, override_ref: Optional[str] = None
) -> Iterator[Tuple[Path, Optional[str]]]:
    if not enabled:
        yield studio_dir, None
        return

    top = _git_out(studio_dir, "rev-parse", "--show-toplevel")
    repo = Path(top) if top else None
    if repo is None:
        yield studio_dir, None
        return

    ref = override_ref if override_ref is not None else _default_branch_ref(repo)
    if ref is None:
        yield studio_dir, None
        return

    if override_ref is None:
        head = _git_out(repo, "rev-parse", "HEAD")
        if head is not None and head == _git_out(repo, "rev-parse", ref) and not _git_out(repo, "status", "--porcelain"):
            yield studio_dir, None
            return

    try:
        rel = studio_dir.resolve().relative_to(repo.resolve())
    except ValueError:
        yield studio_dir, None
        return

    current = _git_out(repo, "rev-parse", "--abbrev-ref", "HEAD")
    tmp = Path(tempfile.mkdtemp(prefix="studio-src-"))
    worktree = tmp / "wt"
    added = False
    try:
        if _git_out(repo, "worktree", "add", "--detach", str(worktree), ref) is None:
            yield studio_dir, None
            return
        added = True
        materialized = worktree / rel
        if not (materialized / "run_phase.py").is_file():
            yield studio_dir, (
                f"read Studio source from the checkout itself — '{rel}' is not a Studio "
                f"source tree in '{ref}'"
            )
            return
        note = None
        if override_ref is not None:
            note = f"read Studio source from '{ref}' — your local checkout is behind it"
        elif current and current != ref:
            note = f"read Studio source from '{ref}' (the source checkout is on '{current}')"
        yield materialized, note
    finally:
        if added:
            _git_out(repo, "worktree", "remove", "--force", str(worktree))
        shutil.rmtree(tmp, ignore_errors=True)


def _source_installer(studio_dir: Path) -> ModuleType:
    installer = studio_dir / "install.py"
    if installer.resolve() == Path(__file__).resolve():
        return sys.modules[__name__]
    spec = importlib.util.spec_from_file_location("studio_source_install", installer)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _collect_source_files(studio_dir: Path) -> List[Path]:
    source_installer = _source_installer(studio_dir)
    files: List[Path] = []

    for f in source_installer.SOURCE_FILES:
        path = studio_dir / f
        if path.exists():
            files.append(Path(f))
        else:
            print(f"  WARNING: {f} is listed in SOURCE_FILES but missing from the Studio source tree; left it out.")

    patterns = [
        source_installer.ROLE_PACK_GLOB,
        source_installer.PROMPT_DOC_GLOB,
        source_installer.PACK_JSON_GLOB,
        source_installer.PACK_DOC_GLOB,
    ]
    for pattern in patterns:
        for path in sorted(studio_dir.glob(pattern)):
            files.append(path.relative_to(studio_dir))

    return files



def _claude_manifest_keys(studio_dir: Path) -> List[str]:
    source_installer = _source_installer(studio_dir)
    keys: List[str] = []
    for name in source_installer.SLASH_COMMANDS:
        if (studio_dir / "commands" / name).is_file():
            keys.append(f".claude/commands/{name}")
    for name in source_installer.WORKFLOW_FILES:
        if (studio_dir / "workflows" / name).is_file():
            keys.append(f".claude/workflows/{name}")
    return keys


def _retired_claude_files(extra: List[str]) -> List[str]:
    return sorted(key for key in extra if key.startswith(".claude/"))


def _historical_orphans(target: Path, manifest: dict) -> List[str]:
    recorded = set(manifest)
    found = []
    for name in RETIRED_SLASH_COMMANDS:
        key = f".claude/commands/{name}"
        if key not in recorded and (target / key).is_file():
            found.append(key)
    return sorted(found)


def studio_owned_claude_paths(target: Path) -> set[str]:
    manifest_path = Path(target) / ".studio" / "MANIFEST.json"
    if os.path.lexists(manifest_path):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"Expected a manifest object in {manifest_path}")
        return {key for key in manifest if key.startswith(".claude/")} | set(
            _historical_orphans(Path(target), manifest)
        )
    commands = {f".claude/commands/{name}" for name in SLASH_COMMANDS + RETIRED_SLASH_COMMANDS}
    return commands | {f".claude/workflows/{name}" for name in WORKFLOW_FILES}


def _manifest_source_path(studio_dir: Path, key: str) -> Path:
    if key.startswith(".claude/"):
        return studio_dir / key.removeprefix(".claude/")
    return studio_dir / key


def _manifest_installed_path(target: Path, key: str) -> Path:
    if key.startswith(".claude/"):
        return target / key
    return target / ".studio" / "source" / key


def _build_manifest(
    manifest_keys: List[str],
    studio_dir: Path,
) -> Dict[str, str]:
    manifest: Dict[str, str] = {}
    for key in manifest_keys:
        full = _manifest_source_path(studio_dir, str(key))
        if full.is_file():
            manifest[str(key)] = _sha256(full)
    return manifest


def _build_principles_block(studio_dir: Path) -> str:
    src = studio_dir / "docs" / "CODING_PRINCIPLES.md"
    raw = src.read_text(encoding="utf-8")
    lines = []
    for line in raw.splitlines():
        if line.startswith("## "):
            lines.append("#" + line)
        elif line.startswith("# "):
            lines.append("#" + line)
        else:
            lines.append(line)
    body = "\n".join(lines)
    return f"{_SENTINEL_BEGIN}\n{body}\n{_SENTINEL_END}"


def _principles_block_stale(target: Path, studio_dir: Path) -> bool:
    claude_md = target / "CLAUDE.md"
    if not claude_md.is_file():
        return False
    try:
        content = claude_md.read_text(encoding="utf-8")
        expected = _build_principles_block(studio_dir)
    except OSError:
        return False
    if _SENTINEL_BEGIN not in content or _SENTINEL_END not in content:
        return True
    start = content.index(_SENTINEL_BEGIN)
    end = content.index(_SENTINEL_END) + len(_SENTINEL_END)
    return content[start:end] != expected


def _inject_principles_into_claude_md(target: Path, studio_dir: Path) -> None:
    block = _build_principles_block(studio_dir)
    claude_md = target / "CLAUDE.md"

    if not claude_md.exists():
        claude_md.write_text(block + "\n", encoding="utf-8")
        print(f"  Created {claude_md} (Studio coding principles only — add your project notes).")
        return

    content = claude_md.read_text(encoding="utf-8")

    if _SENTINEL_BEGIN in content:
        before = content[: content.index(_SENTINEL_BEGIN)]
        after = content[content.index(_SENTINEL_END) + len(_SENTINEL_END) :]
        claude_md.write_text(before + block + after, encoding="utf-8")
    else:
        lines = content.split("\n")
        insert_idx = 0
        for i, line in enumerate(lines):
            if line.startswith("# ") and not line.startswith("## "):
                insert_idx = i + 1
                while insert_idx < len(lines) and lines[insert_idx].strip() == "":
                    insert_idx += 1
                break

        lines.insert(insert_idx, block + "\n")
        claude_md.write_text("\n".join(lines), encoding="utf-8")


_CODEX_GUIDE_MARKER = "follow the matching file in `.claude/commands/`"


def _install_codex_workflow_guide(target: Path) -> None:
    commands = target / ".claude/commands"
    if not all((commands / name).is_file() for name in ("spec.md", "forge.md", "run-phase.md", "run-studio-phase.md")):
        return
    agents = target / "AGENTS.md"
    guide = ("Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/spec`, `/forge`, "
             "`/run-phase` and `/run-studio-phase`, " + _CODEX_GUIDE_MARKER + " and use "
             "`.studio/source/run_phase.py`. Those files are a local Studio install: if they are missing, "
             "Studio is not set up in this checkout.")
    content = agents.read_text(encoding="utf-8") if agents.exists() else ""
    lines = content.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if _CODEX_GUIDE_MARKER in line:
            lines[index] = guide + "\n"
            updated = "".join(lines)
            if updated != content:
                agents.write_text(updated, encoding="utf-8")
            return
    if not content:
        separator = ""
    elif content.endswith("\n"):
        separator = "\n"
    else:
        separator = "\n\n"
    agents.write_text(content + separator + guide + "\n", encoding="utf-8")


def install_studio(
    target: Path,
    studio_dir: Optional[Path] = None,
    source_path_override: Optional[Path] = None,
    install_hook: bool = True,
    install_finish_check: bool = True,
) -> Path:
    if studio_dir is None:
        studio_dir = _get_studio_root()

    target = Path(target).resolve()
    dot_studio = target / ".studio"
    source_dest = dot_studio / "source"
    commands_dest = target / ".claude" / "commands"

    source_installer = _source_installer(studio_dir)
    source_files = _collect_source_files(studio_dir)

    for rel in source_files:
        src = studio_dir / rel
        dst = source_dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and src.samefile(dst):
            continue
        shutil.copy2(src, dst)

    _copy_finish_check(studio_dir, target)

    commands_src = studio_dir / "commands"
    for cmd_name in source_installer.SLASH_COMMANDS:
        src = commands_src / cmd_name
        if not src.exists():
            continue
        commands_dest.mkdir(parents=True, exist_ok=True)
        dst = commands_dest / cmd_name
        if dst.exists() and src.samefile(dst):
            continue
        shutil.copy2(src, dst)

    _install_codex_workflow_guide(target)

    workflows_dest = target / ".claude" / "workflows"
    workflows_src = studio_dir / "workflows"
    for wf_name in source_installer.WORKFLOW_FILES:
        src = workflows_src / wf_name
        if not src.exists():
            continue
        workflows_dest.mkdir(parents=True, exist_ok=True)
        dst = workflows_dest / wf_name
        if dst.exists() and src.samefile(dst):
            continue
        shutil.copy2(src, dst)

    (dot_studio / "output").mkdir(parents=True, exist_ok=True)
    (dot_studio / "knowledge").mkdir(parents=True, exist_ok=True)

    manifest_keys = [str(p) for p in source_files] + _claude_manifest_keys(studio_dir)
    manifest = _build_manifest(manifest_keys, studio_dir)
    manifest_path = dot_studio / "MANIFEST.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    git = _git_info(studio_dir.parent)
    version_path = dot_studio / "VERSION"
    source_path = studio_dir
    if source_path_override is not None:
        source_path = source_path_override
    elif studio_dir.resolve() == source_dest.resolve():
        prior = _recorded_upstream_source(version_path, source_dest.resolve())
        if prior is not None:
            source_path = prior
    version_info = {
        "installed_at": now,
        "source_path": str(source_path),
        "commit": git.get("commit", "unknown"),
        "commit_date": git.get("commit_date", ""),
        "file_count": len(manifest),
    }
    version_path.write_text(
        json.dumps(version_info, indent=2), encoding="utf-8"
    )

    _inject_principles_into_claude_md(target, studio_dir)

    hook_enabled = install_hook and not (dot_studio / UPDATE_CHECK_SENTINEL).exists()
    _install_sessionstart_hook(target, enabled=hook_enabled)

    finish_check_enabled = (
        install_finish_check and not (dot_studio / FINISH_CHECK_SENTINEL).exists()
    )
    _install_stop_hook(target, enabled=finish_check_enabled)
    _install_board_capture_hook(target)
    guard = _copy_command_guard(studio_dir, target)
    if guard is not None:
        _install_command_guard_hook(target, guard)

    return dot_studio


def installed_display_path(rel: str) -> str:
    if rel.startswith(".claude/"):
        return rel
    return f".studio/source/{rel}"


def check_studio(target: Path, studio_dir: Optional[Path] = None, fetch: bool = True) -> dict:
    target = Path(target).resolve()
    dot_studio = target / ".studio"
    version_path = dot_studio / "VERSION"
    manifest_path = dot_studio / "MANIFEST.json"

    if not version_path.exists():
        return {"installed": False, "up_to_date": False, "changed": [], "missing": [], "extra": [], "retired": [], "locally_modified": [], "claude_md_stale": False, "source_note": None, "warning": None, "staleness": None}

    auto_resolved = studio_dir is None
    studio_dir, warning = _resolve_source_dir(target, studio_dir)
    enabled = auto_resolved and warning is None

    staleness = _source_staleness(studio_dir, fetch=fetch) if enabled else None
    override_ref = staleness.remote_ref if (staleness and staleness.is_stale) else None

    installed_manifest: Dict[str, str] = {}
    if manifest_path.exists():
        try:
            installed_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError):
            installed_manifest = {}

    with _source_at_default_branch(studio_dir, enabled, override_ref) as (source_dir, source_note):
        source_files = _collect_source_files(source_dir)
        manifest_keys = [str(p) for p in source_files] + _claude_manifest_keys(source_dir)
        source_manifest = _build_manifest(manifest_keys, source_dir)

        changed: List[str] = []
        missing: List[str] = []
        extra: List[str] = []

        for rel, sha in source_manifest.items():
            if rel not in installed_manifest:
                missing.append(rel)
            elif installed_manifest[rel] != sha:
                changed.append(rel)

        for rel in installed_manifest:
            if rel not in source_manifest:
                extra.append(rel)

        locally_modified: List[str] = []
        for rel, recorded_sha in installed_manifest.items():
            f = _manifest_installed_path(target, rel)
            if f.is_file() and _sha256(f) != recorded_sha:
                locally_modified.append(rel)
        locally_modified.sort()

        claude_md_stale = _principles_block_stale(target, source_dir)

    retired = _retired_claude_files(extra)
    orphaned = _historical_orphans(target, installed_manifest)

    up_to_date = (
        not changed
        and not missing
        and not retired
        and not orphaned
        and not claude_md_stale
        and not (staleness and staleness.is_stale)
    )

    return {
        "installed": True,
        "up_to_date": up_to_date,
        "changed": changed,
        "missing": missing,
        "extra": extra,
        "retired": retired,
        "orphaned": orphaned,
        "locally_modified": locally_modified,
        "claude_md_stale": claude_md_stale,
        "source_note": source_note,
        "warning": warning,
        "staleness": asdict(staleness) if staleness else None,
    }


def update_studio(
    target: Path, studio_dir: Optional[Path] = None, force: bool = False, fetch: bool = True,
    install_hook: bool = True, pull_source: bool = False,
    install_finish_check: bool = True,
) -> dict:
    target = Path(target).resolve()
    dot_studio = target / ".studio"

    if not (dot_studio / "VERSION").exists():
        raise FileNotFoundError(
            f"Studio not installed at {target}. Run 'init' first."
        )

    hook_enabled = install_hook and not (dot_studio / UPDATE_CHECK_SENTINEL).exists()
    _install_sessionstart_hook(target, enabled=hook_enabled)

    finish_check_enabled = (
        install_finish_check and not (dot_studio / FINISH_CHECK_SENTINEL).exists()
    )
    _install_stop_hook(target, enabled=finish_check_enabled)
    _install_board_capture_hook(target)

    auto_resolved = studio_dir is None
    source_dir, warning = _resolve_source_dir(target, studio_dir)
    enabled = auto_resolved and warning is None

    if warning is not None:
        return {
            "skipped_no_source": True,
            "updated": 0,
            "added": 0,
            "removed": 0,
            "retired": [],
            "locally_modified": [],
            "claude_md_refreshed": False,
            "source_note": None,
            "warning": warning,
            "staleness": None,
            "source_pull": None,
        }

    staleness = _source_staleness(source_dir, fetch=fetch) if enabled else None

    do_pull = enabled and (pull_source or _source_auto_pull_enabled(source_dir))
    source_pull = None
    if do_pull and staleness and staleness.is_stale:
        source_pull = _fast_forward_source(source_dir, staleness)
        if source_pull.pulled:
            staleness = None

    override_ref = staleness.remote_ref if (staleness and staleness.is_stale) else None

    with _source_at_default_branch(source_dir, enabled, override_ref) as (effective_dir, source_note):
        _copy_finish_check(effective_dir, target)
        _install_stop_hook(target, enabled=finish_check_enabled)
        guard = _copy_command_guard(effective_dir, target)
        if guard is not None:
            _install_command_guard_hook(target, guard)

        status = check_studio(target, effective_dir)

        if status["up_to_date"] and not (staleness and staleness.is_stale):
            _install_codex_workflow_guide(target)
            return {"updated": 0, "added": 0, "removed": 0, "retired": [], "locally_modified": status["locally_modified"], "claude_md_refreshed": False, "source_note": source_note, "warning": warning, "staleness": asdict(staleness) if staleness else None, "source_pull": asdict(source_pull) if source_pull else None}

        locally_modified = status.get("locally_modified", [])
        if locally_modified and not force:
            return {"blocked": True, "locally_modified": locally_modified,
                    "updated": 0, "added": 0, "removed": 0, "retired": [], "claude_md_refreshed": False, "source_note": source_note, "warning": warning, "staleness": asdict(staleness) if staleness else None, "source_pull": asdict(source_pull) if source_pull else None}

        override = source_dir if effective_dir != source_dir else None
        install_studio(target, effective_dir, source_path_override=override,
                       install_hook=install_hook,
                       install_finish_check=install_finish_check)

        retired = status.get("retired", [])
        for key in retired:
            _manifest_installed_path(target, key).unlink(missing_ok=True)

        return {
            "updated": len(status["changed"]),
            "added": len(status["missing"]),
            "removed": len(retired),
            "retired": retired,
            "orphaned": status.get("orphaned", []),
            "locally_modified": locally_modified,
            "claude_md_refreshed": status.get("claude_md_stale", False),
            "source_note": source_note,
            "warning": warning,
            "staleness": asdict(staleness) if staleness else None,
            "source_pull": asdict(source_pull) if source_pull else None,
        }
